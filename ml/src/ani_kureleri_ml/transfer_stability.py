"""A30.5 validation across seeds, using the read-only A30.4 feature cache."""
import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3

import torch

from .config import TrainingConfig
from .emotions import EMOTION_CLASSES
from .face_control import Features, a22_evaluation, accepted_identities, digest, fit_feature_head
from .face_prepare import sha
from .metrics import classification_metrics
from .train import load_checkpoint, make_optimizer, make_split_loader, write_json
from .train_seeds import aggregate_seeds
from .training_protocol import make_loss, seed_everything


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_inputs(root, reference):
    source = root / "A30.4"
    manifest = read_json(source / "feature_cache_manifest.json")
    protocol = reference["protocol"]
    cache = source / "features.sqlite"
    if sha(cache) != protocol["feature_db_sha"] or manifest["feature_db_sha256"] != protocol["feature_db_sha"]:
        raise ValueError("A30.4 feature cache digest differs")
    with closing(sqlite3.connect(cache.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        provenance = json.loads(db.execute("SELECT value FROM provenance WHERE id=1").fetchone()[0])
        rows = db.execute(
            "SELECT split,id,label,crop_sha,feature,feature_sha FROM embeddings ORDER BY split,id"
        ).fetchall()
    identities = [row[:4] for row in rows]
    if (provenance != manifest["config"] or provenance != protocol["features"]
            or Counter(s for s, *_ in rows) != {"train": 3676, "val": 1017}
            or digest(json.dumps(identities).encode()) != provenance["sample_order_sha256"]
            or identities != [(x["split"], x["id"], x["label"], x["crop_sha256"])
                              for x in manifest["samples"]]):
        raise ValueError("A30.4 sample or feature provenance differs")
    prepared = root / "A30/prepared/faces.sqlite"
    with closing(sqlite3.connect(prepared.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        face_rows = db.execute(
            "SELECT sample_id,split,label,status,crop_sha FROM faces "
            "WHERE split='val' ORDER BY split,sample_id"
        ).fetchall()
    if len(face_rows) != 2106 or accepted_identities(face_rows) != [r for r in identities if r[0] == "val"]:
        raise ValueError("Validation and fallback IDs differ from prepared records")
    data = [(split, identity, label, feature, checksum) for split, identity, label, _, feature, checksum in rows]
    return Features(data, "train"), Features(data, "val"), face_rows


def run(root):
    torch.set_num_threads(4)
    source = root / "A30.4"
    reference = read_json(source / "result.json")
    protocol = reference["protocol"]
    if sha(source / "best_model.pt") != reference["best_checkpoint_sha256"] or protocol["seed"] != 42:
        raise ValueError("A30.4 seed 42 reference differs")
    train, val, face_rows = load_inputs(root, reference)
    counts = {emotion: int((train.labels == i).sum()) for i, emotion in enumerate(EMOTION_CLASSES)}
    if counts != protocol["train_counts"] or protocol["optimizer"] != "AdamW" or protocol["head"] != "linear_512_to_7":
        raise ValueError("A30.4 training contract differs")
    output = root / "A30.5"
    output.mkdir(exist_ok=True)
    rows = [(42, reference)]
    for seed in (123, 2026):
        if (output / "PAUSE").exists():
            return
        snapshot = {**protocol, "seed": seed}
        config = TrainingConfig(
            seed=seed, batch_size=protocol["batch_size"], num_workers=protocol["num_workers"],
            learning_rate=protocol["lr"], weight_decay=protocol["wd"], epochs=protocol["max_epochs"],
            class_weighting=protocol["class_weighting"], selection_metric=protocol["selection"],
        )
        seed_everything(seed)
        loaders = [make_split_loader(dataset, config, dataset.split) for dataset in (train, val)]
        head = torch.nn.Linear(512, len(EMOTION_CLASSES))
        loss = make_loss(config, counts)
        if loss.weight.tolist() != protocol["class_weights"]:
            raise ValueError("A30.4 class weights differ")
        optimizer = make_optimizer(head, config)
        target = output / f"seed_{seed}"
        target.mkdir(exist_ok=True)
        print(f"A30.5 seed {seed}", flush=True)
        fitted = fit_feature_head(target, snapshot, config, head, optimizer, loaders, loss)
        if fitted is None:
            return
        best, _, history, _ = fitted
        chosen = load_checkpoint(best, head, "cpu")
        if chosen["config"] != snapshot:
            raise ValueError("Seed checkpoint provenance differs")
        with torch.inference_mode():
            guesses = head(val.values).argmax(1)
        face = classification_metrics(val.labels, guesses)
        recorded = history[chosen["epoch"] - 1]["validation"]
        if face["confusion_matrix"] != recorded["confusion_matrix"]:
            raise ValueError("Best epoch validation counts differ")
        face["loss"] = recorded["loss"]
        comparison = a22_evaluation(
            face_rows, val, guesses, root, protocol["features"]["face_provenance"]["manifest_sha256"])
        if comparison["a22_full"] != reference["a22_full"] or comparison["a22_face_subset"] != reference["a22_face_subset"]:
            raise ValueError("A22 validation comparison differs")
        row = {"best_epoch": chosen["epoch"], "epochs": len(history),
               "libreface_face_subset": face, **comparison, "best_checkpoint_sha256": sha(best),
               "protocol": snapshot}
        write_json(target / "result.json", row)
        rows.append((seed, row))

    def summarize(key):
        return aggregate_seeds([{"seed": seed, "best_epoch": result["best_epoch"],
                                "epochs": result["epochs"], **result[key]} for seed, result in rows])

    a25 = read_json(root / "A25/aggregate.json")
    write_json(output / "aggregate.json", {
        "face_subset": summarize("libreface_face_subset"), "hybrid_full": summarize("hybrid_full"),
        "a22_face_subset": reference["a22_face_subset"], "a22_full": reference["a22_full"],
        "a25_full": {"aggregate": a25["aggregate"], "per_class_f1": a25["per_class_f1"]},
        "seed_42_reused": True, "feature_extraction_runs": 0, "cache_sha256": protocol["feature_db_sha"],
        "face_validation_samples": 1017, "fallback_validation_samples": 1089,
    })
    print("A30.5 complete", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=Path("ml/artifacts"))
    run(parser.parse_args().artifacts)
