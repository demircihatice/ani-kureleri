"""A31.3 local scene pilot. Only explicit human-free train/val reviews are eligible."""
import argparse
from collections import Counter
from contextlib import closing
from dataclasses import asdict
import json
from pathlib import Path
import sqlite3
import time
from zipfile import ZipFile

import numpy as np
import torch
from torch.utils.data import TensorDataset

from .config import TrainingConfig
from .emoset_prepare import (
    SCENE_CLASSES, SPLITS, near_cross_split, package_prefix, read_bytes, rgb_image,
)
from .face_control import ImageNetEncoder, digest, verify_feature
from .face_prepare import config_guard, peak_ram, sha
from .metrics import classification_metrics, confusion_metrics
from .train import (
    BestValidation, capture_training_state, make_optimizer, make_split_loader,
    restore_training_state, write_json,
)
from .training_protocol import seed_everything

ARTIFACTS = Path("ml/artifacts")
WEIGHTS = ARTIFACTS / "pretrained/checkpoints/resnet18-f37072fd.pth"
TARGETS = {
    split: {name: (226 if split == "train" else 39) if name == "excitement"
            else (256 if split == "train" else 64) for name in SCENE_CLASSES}
    for split in SPLITS
}
CONFIG = TrainingConfig(batch_size=32, epochs=20, pretrained=True, class_weighting="none")
CPU_THREADS = 4


def pilot_manifest(output, clean):
    candidates = json.loads((output / "candidates.json").read_text(encoding="utf-8"))
    decisions_path = output / "decisions.json"
    raw = decisions_path.read_bytes()
    decisions = json.loads(raw)
    reviewed = {}
    counts = {split: Counter() for split in SPLITS}
    rows = candidates["candidates"]
    ids = {row["review_id"] for row in rows}
    if (len(ids) != len(rows) or decisions.keys() - ids
            or set(decisions.values()) - {"accept", "reject", "uncertain"}
            or candidates["classes"] != list(SCENE_CLASSES)):
        raise ValueError("Invalid review IDs, decisions or class order")
    clean_hash = sha(clean)
    if candidates["source"]["manifest_sha256"] != clean_hash:
        raise ValueError("Clean manifest hash differs from review source")
    for row in rows:
        split, label = row["split"], row["scene_label"]
        if split not in SPLITS or label not in SCENE_CLASSES:
            raise ValueError("Unexpected review split or class")
        if decisions.get(row["review_id"]) == "accept" and counts[split][label] < TARGETS[split][label]:
            identity = row["sample_id"]
            if identity in reviewed:
                raise ValueError("Duplicate reviewed sample ID")
            reviewed[identity] = row
            counts[split][label] += 1
    if counts != TARGETS:
        raise ValueError(f"Pilot class counts differ from approved targets: {counts}")

    matches = {}
    with clean.open(encoding="utf-8") as stream:
        for line in stream:
            source = json.loads(line)
            identity = source["sample_id"]
            if identity not in reviewed:
                continue
            if identity in matches or any(reviewed[identity].get(k) != v for k, v in source.items()):
                raise ValueError("Clean source differs from reviewed sample")
            matches[identity] = source | {"review_id": reviewed[identity]["review_id"],
                                          "human_review": "accepted"}
    if matches.keys() != reviewed.keys():
        raise ValueError("Reviewed samples missing from clean manifest")
    selected = [matches[identity] for identity in reviewed]
    for field in ("image_member", "image_sha256", "pixel_sha256"):
        if len({row[field] for row in selected}) != len(selected):
            raise ValueError(f"Pilot duplicate: {field}")
    visual = [(row["split"], row["split_row"], row["dhash"], row["width"], row["height"])
              for row in selected]
    if next(near_cross_split(visual), None) is not None:
        raise ValueError("Pilot has a potential near duplicate across splits")
    if decisions_path.read_bytes() != raw:
        raise ValueError("Decisions changed during manifest validation")
    result = {"source": candidates["source"], "decisions_sha256": digest(raw),
              "scene_classes": list(SCENE_CLASSES), "class_counts": TARGETS,
              "review_totals": dict(Counter(decisions.values())),
              "split_counts": {s: sum(TARGETS[s].values()) for s in SPLITS},
              "cross_split_near_matches": 0, "samples": selected}
    target = output / "pilot_manifest.json"
    if target.exists() and json.loads(target.read_text(encoding="utf-8")) != result:
        raise ValueError("Existing pilot manifest differs from verified input")
    write_json(target, result)
    return result


def extract(archive_path, output, manifest, encoder):
    rows = manifest["samples"]
    config = encoder.config | {"pilot_sha256": sha(output / "pilot_manifest.json"),
                               "dimension": 512, "dtype": "float32-le", "augmentation": "none"}
    with closing(sqlite3.connect(output / "features.sqlite")) as db, ZipFile(archive_path) as archive:
        config_guard(db, config)
        prefix = package_prefix(archive)
        db.execute("""CREATE TABLE IF NOT EXISTS embeddings(
            id TEXT PRIMARY KEY, image_sha TEXT, feature BLOB, feature_sha TEXT, seconds REAL)""")
        db.commit()
        existing = {identity: (image_hash, blob, feature_hash) for identity, image_hash, blob, feature_hash
                    in db.execute("SELECT id,image_sha,feature,feature_sha FROM embeddings")}
        if existing.keys() - {row["sample_id"] for row in rows}:
            raise ValueError("Unexpected IDs in feature cache")
        values = {}
        for start in range(0, len(rows), CONFIG.batch_size):
            if (output / "PAUSE").exists():
                return None
            tick = time.perf_counter()
            pending, images = [], []
            for row in rows[start:start + CONFIG.batch_size]:
                identity, expected = row["sample_id"], row["image_sha256"]
                if identity in existing:
                    image_hash, blob, feature_hash = existing[identity]
                    if image_hash != expected:
                        raise ValueError("Cached image digest differs")
                    values[identity] = verify_feature(blob, feature_hash)
                else:
                    raw = read_bytes(archive, prefix + row["image_member"])
                    if digest(raw) != expected:
                        raise ValueError(f"Pilot image digest differs: {identity}")
                    images.append(rgb_image(raw))
                    pending.append((identity, expected))
            if pending:
                encoded = encoder.encode(images)
                if encoded.shape != (len(pending), 512) or not np.isfinite(encoded).all():
                    raise ValueError("Invalid scene features")
                seconds = (time.perf_counter() - tick) / len(pending)
                batch = []
                for (identity, expected), value in zip(pending, encoded):
                    blob = value.astype("<f4").tobytes()
                    feature_hash = digest(blob)
                    values[identity] = verify_feature(blob, feature_hash)
                    batch.append((identity, expected, blob, feature_hash, seconds))
                with db:
                    db.executemany("INSERT INTO embeddings VALUES (?,?,?,?,?)", batch)
            if start % 256 == 0 or len(values) == len(rows):
                print(f"Features {len(values)}/{len(rows)}", flush=True)
        seconds = db.execute("SELECT SUM(seconds) FROM embeddings").fetchone()[0]
    write_json(output / "feature_manifest.json", config | {
        "samples": len(rows), "split_counts": manifest["split_counts"], "extraction_seconds": seconds,
        "sample_ids": {s: [row["sample_id"] for row in rows if row["split"] == s] for s in SPLITS},
        "cache_sha256": sha(output / "features.sqlite"),
    })
    datasets = {}
    for split in SPLITS:
        subset = [row for row in rows if row["split"] == split]
        datasets[split] = TensorDataset(
            torch.from_numpy(np.stack([values[row["sample_id"]] for row in subset])),
            torch.tensor([SCENE_CLASSES.index(row["scene_label"]) for row in subset]),
        )
    return datasets, config, seconds


def evaluate(head, loader, loss, optimizer=None):
    training = optimizer is not None
    head.train(training)
    true, predicted = [], []
    total_loss = 0.0
    with torch.set_grad_enabled(training):
        for vectors, labels in loader:
            logits = head(vectors)
            value = loss(logits, labels)
            if not torch.isfinite(value):
                raise ValueError("Nonfinite scene loss")
            if training:
                optimizer.zero_grad(set_to_none=True)
                value.backward()
                optimizer.step()
            total_loss += value.item() * len(labels)
            true.extend(labels.tolist())
            predicted.extend(logits.detach().argmax(1).tolist())
    return classification_metrics(true, predicted, classes=SCENE_CLASSES) | {
        "loss": total_loss / len(true), "samples": len(true),
    }


def save(path, payload):
    temporary = path.with_suffix(".tmp")
    torch.save(payload, temporary)
    temporary.replace(path)


def fit(output, datasets, feature_config, feature_seconds):
    seed_everything(CONFIG.seed)
    snapshot = {"training": asdict(CONFIG), "experiment": "A31.3 scene linear head",
                "encoder": feature_config, "patience": 5, "min_delta": 0.0001,
                "cpu_threads": CPU_THREADS, "optimizer": "AdamW", "loss": "CrossEntropyLoss"}
    head = torch.nn.Linear(512, len(SCENE_CLASSES))
    optimizer = make_optimizer(head, CONFIG)
    loss = torch.nn.CrossEntropyLoss()
    train, val = (make_split_loader(datasets[s], CONFIG, s) for s in SPLITS)
    train_eval = make_split_loader(datasets["train"], CONFIG, "val")
    selection, history, best = BestValidation(), [], None
    last_path, best_path = output / "last_head.pt", output / "best_head.pt"
    if last_path.exists():
        saved = torch.load(last_path, map_location="cpu", weights_only=True)
        if saved["config"] != snapshot or saved["class_names"] != list(SCENE_CLASSES):
            raise ValueError("Scene training checkpoint provenance differs")
        head.load_state_dict(saved["model_state_dict"], strict=True)
        selection, history = restore_training_state(saved, optimizer, train, val)
        best = saved["best"]
    for epoch in range(len(history) + 1, CONFIG.epochs + 1):
        if selection.bad_epochs >= selection.patience:
            break
        if (output / "PAUSE").exists():
            return None
        start = time.perf_counter()
        online = evaluate(head, train, loss, optimizer)
        train_metrics = evaluate(head, train_eval, loss)
        val_metrics = evaluate(head, val, loss)
        is_best, stop = selection.update(val_metrics["macro_f1"])
        state = {k: v.detach().clone() for k, v in head.state_dict().items()}
        if is_best:
            best = {"config": snapshot, "class_names": list(SCENE_CLASSES), "epoch": epoch,
                    "validation_macro_f1": selection.best, "model_state_dict": state}
        history.append({"epoch": epoch, "online_train_loss": online["loss"], "train": train_metrics,
                        "val": val_metrics, "seconds": time.perf_counter() - start})
        save(last_path, {"config": snapshot, "class_names": list(SCENE_CLASSES), "epoch": epoch,
                         "validation_macro_f1": selection.best, "model_state_dict": state, "best": best,
                         "training_state": capture_training_state(optimizer, selection, history, train, val)})
        if is_best:
            save(best_path, best)
        print(f"Epoch {epoch}: validation Macro-F1 {val_metrics['macro_f1']:.6f}", flush=True)
        if stop:
            break
    save(best_path, best)
    selected = history[best["epoch"] - 1]
    train_counts = torch.bincount(datasets["train"].tensors[1], minlength=len(SCENE_CLASSES))
    val_labels = datasets["val"].tensors[1]
    majority_index = int(train_counts.argmax())
    support = torch.bincount(val_labels, minlength=len(SCENE_CLASSES)).double()
    uniform = support[:, None].expand(-1, len(SCENE_CLASSES)) / len(SCENE_CLASSES)
    metrics = {
        "best_epoch": best["epoch"], "epochs_completed": len(history),
        "early_stopped": selection.bad_epochs >= selection.patience,
        "best_train": selected["train"], "best_validation": selected["val"],
        "train_minus_validation": {k: selected["train"][k] - selected["val"][k]
                                   for k in ("macro_f1", "balanced_accuracy", "accuracy", "loss")},
        "majority": classification_metrics(val_labels, torch.full_like(val_labels, majority_index),
                                           classes=SCENE_CLASSES) | {"predicted_class": SCENE_CLASSES[majority_index]},
        "uniform": confusion_metrics(uniform, SCENE_CLASSES) | {"method": "expected confusion, uniform IID"},
        "feature_extraction_seconds": feature_seconds,
        "training_seconds": sum(row["seconds"] for row in history),
        "peak_process_ram_bytes": peak_ram(), "best_checkpoint_bytes": best_path.stat().st_size,
        "last_checkpoint_bytes": last_path.stat().st_size, "history": history,
    }
    write_json(output / "validation_confusion.json", {
        "class_order": list(SCENE_CLASSES), "rows": "true", "columns": "predicted",
        "counts": selected["val"]["confusion_matrix"],
    })
    write_json(output / "metrics.json", metrics)
    return metrics


def run(archive, output, clean, weights):
    torch.set_num_threads(CPU_THREADS)
    torch.set_num_interop_threads(1)
    with closing(sqlite3.connect(output / "run_lock.sqlite", timeout=0)) as lock:
        lock.execute("BEGIN EXCLUSIVE")
        manifest = pilot_manifest(output, clean)
        print(f"Verified pilot: {manifest['split_counts']}", flush=True)
        if sha(archive) != manifest["source"]["archive_sha256"]:
            raise ValueError("EmoSet archive hash differs from review source")
        cached = extract(archive, output, manifest, ImageNetEncoder(weights))
        if cached is not None and fit(output, *cached) is not None:
            print("A31.3 complete; validation metrics saved", flush=True)
        else:
            print("A31.3 paused; committed batches and epochs retained", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--output", type=Path, default=ARTIFACTS / "A31.3")
    parser.add_argument("--clean", type=Path, default=ARTIFACTS / "A31.2/clean_manifest.jsonl")
    parser.add_argument("--weights", type=Path, default=WEIGHTS)
    args = parser.parse_args()
    run(args.archive, args.output, args.clean, args.weights)


if __name__ == "__main__":
    main()
