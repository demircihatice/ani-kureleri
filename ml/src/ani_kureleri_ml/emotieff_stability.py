"""Evaluate four additional heads strictly from the read-only EmotiEffLib cache."""
import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from statistics import mean, stdev

import torch

from .config import TrainingConfig
from .emotions import EMOTION_CLASSES
from .emotieff_transfer import DIMENSION, FACE_COUNTS, SPLIT_COUNTS, compare
from .face_control import Features, accepted_identities, digest, fit_feature_head
from .face_prepare import sha
from .train import load_checkpoint, make_optimizer, make_split_loader, write_json
from .training_protocol import make_loss, seed_everything
from .transfer_stability import read_json


SEEDS = (42, 123, 2026)
SCOPES = {"same_faces": "emotiefflib_head", "full_validation": "emotiefflib_with_a22_fallback"}
METRICS = ("macro_f1", "balanced_accuracy", "accuracy", "top2_accuracy", "macro_top2_recall")


def cached_inputs(artifacts, cache, protocol):
    feature_db = cache / "features.sqlite"
    if sha(feature_db) != protocol["feature_db_sha"]:
        raise ValueError("EmotiEffLib feature cache SHA-256 differs")
    with closing(sqlite3.connect(feature_db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        provenance = json.loads(db.execute("SELECT value FROM provenance WHERE id=1").fetchone()[0])
        rows = db.execute(
            "SELECT split,id,label,crop_sha,feature,feature_sha FROM embeddings "
            "WHERE split IN ('train','val') ORDER BY split,id"
        ).fetchall()
    with closing(sqlite3.connect((artifacts / "A30/prepared/faces.sqlite").resolve().as_uri()
                                 + "?mode=ro", uri=True)) as db:
        face_rows = db.execute(
            "SELECT sample_id,split,label,status,crop_sha FROM faces "
            "WHERE split IN ('train','val') ORDER BY split,sample_id"
        ).fetchall()
    identities = [row[:4] for row in rows]
    if (provenance != protocol["features"] or provenance["dimension"] != DIMENSION
            or Counter(row[0] for row in rows) != FACE_COUNTS
            or Counter(row[1] for row in face_rows) != SPLIT_COUNTS
            or identities != accepted_identities(face_rows)
            or digest(json.dumps(identities).encode()) != provenance["sample_order_sha256"]
            or sha(artifacts / "A20/emotic_clean_manifest.jsonl") != provenance["face_provenance"]["manifest_sha256"]):
        raise ValueError("EmotiEffLib feature provenance or sample identities differ")
    embeddings = [(split, identity, label, feature, checksum) for split, identity, label, _, feature, checksum in rows]
    return Features(embeddings, "train", dimension=DIMENSION), Features(embeddings, "val", dimension=DIMENSION), face_rows


def summarize(metrics):
    def stats(values):
        return {"mean": mean(values), "std": stdev(values)}

    return {key: stats([row[key] for row in metrics]) for key in METRICS} | {
        "per_class": {
            label: {key: stats([row["per_class"][label][key] for row in metrics])
                    for key in ("f1", "top2_recall")} | {"support": metrics[0]["per_class"][label]["support"]}
            for label in EMOTION_CLASSES
        },
    }


def run(artifacts):
    torch.set_num_threads(4)
    cache = artifacts / "emotieff_transfer"
    sources = {"inverse_sqrt": cache, "effective_number": cache / "effective_number"}
    references = {method: read_json(folder / "result.json") for method, folder in sources.items()}
    protocol = references["inverse_sqrt"]["protocol"]
    train, val, face_rows = cached_inputs(artifacts, cache, protocol)
    counts = {label: int((train.labels == index).sum()) for index, label in enumerate(EMOTION_CLASSES)}
    output = cache / "stability"
    aggregates = {}
    for method, source in sources.items():
        reference = references[method]
        original = reference["protocol"]
        if (original["seed"] != 42 or original["optimizer"] != "AdamW"
                or original["class_weighting"] != method or original["train_counts"] != counts
                or original["feature_db_sha"] != protocol["feature_db_sha"]
                or original["features"] != protocol["features"] or reference["test_evaluations"] != 0):
            raise ValueError(f"{method} seed 42 protocol differs")
        records = []
        for seed in SEEDS:
            snapshot = original | {"seed": seed}
            config = TrainingConfig(
                seed=seed, batch_size=snapshot["batch_size"], num_workers=snapshot["num_workers"],
                learning_rate=snapshot["lr"], weight_decay=snapshot["wd"], epochs=snapshot["max_epochs"],
                class_weighting=method, effective_number_beta=snapshot.get("effective_number_beta", .999),
                selection_metric=snapshot["selection"],
            )
            seed_everything(seed)
            head = torch.nn.Linear(DIMENSION, len(EMOTION_CLASSES))
            loss = make_loss(config, counts)
            if loss.weight.tolist() != snapshot["class_weights"]:
                raise ValueError(f"{method} class weights differ")
            target = output / method / f"seed_{seed}"
            target.mkdir(parents=True, exist_ok=True)
            if seed == 42:
                best = source / "best_model.pt"
                if sha(best) != reference["best_checkpoint_sha256"]:
                    raise ValueError(f"{method} seed 42 checkpoint differs")
                epochs = reference["epochs"]
            else:
                loaders = [make_split_loader(data, config, data.split) for data in (train, val)]
                print(f"{method} seed {seed}", flush=True)
                fitted = fit_feature_head(target, snapshot, config, head, make_optimizer(head, config), loaders, loss)
                if fitted is None:
                    return
                best, _, history, _ = fitted
                epochs = len(history)
            chosen = load_checkpoint(best, head, "cpu")
            if chosen["config"] != snapshot:
                raise ValueError("Checkpoint configuration differs")
            with torch.inference_mode():
                scores = head.eval()(val.values)
            result = compare(artifacts, face_rows, val, scores,
                             snapshot["features"]["face_provenance"]["manifest_sha256"], None, analyze_overlap=True)
            for scope, key in SCOPES.items():
                expected = reference[scope][key] if seed == 42 else (
                    history[chosen["epoch"] - 1]["validation"] if scope == "same_faces" else None)
                if expected is not None and result[scope][key]["confusion_matrix"] != expected["confusion_matrix"]:
                    raise ValueError("Best checkpoint predictions differ from recorded validation")
            if any(result[key] != reference[key] for key in ("face_val_ids", "full_val_ids")):
                raise ValueError("Validation IDs differ from seed 42")
            record = result | {"seed": seed, "protocol": snapshot, "best_epoch": chosen["epoch"],
                               "epochs": epochs, "best_checkpoint_sha256": sha(best)}
            write_json(target / "result.json", record)
            records.append(record)
        aggregates[method] = {scope: summarize([record[scope][key] for record in records])
                              for scope, key in SCOPES.items()}

    counts_by_status = Counter((split, status) for _, split, label, status, _ in face_rows if label == "shame")
    write_json(output / "aggregate.json", {
        "seeds": SEEDS, "std": "sample", "methods": aggregates, "train_face_counts": counts,
        "shame_face_status": {split: {status: count for (part, status), count in counts_by_status.items()
                                     if part == split} for split in ("train", "val")},
        "cache_sha256": protocol["feature_db_sha"], "feature_extraction_runs": 0, "test_evaluations": 0,
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=Path("ml/artifacts"))
    run(parser.parse_args().artifacts)
