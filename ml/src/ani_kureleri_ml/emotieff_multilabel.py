"""Paired BCE head pilot with the original face cache and a separate train-only extension."""
import argparse
from io import BytesIO
import json
from pathlib import Path

import numpy as np
from PIL import Image
import torch
from torch.utils.data import TensorDataset

from .config import TrainingConfig
from .emotic import extract_train_person
from .emotic_multilabel_audit import aligned_face, bounds, inventory
from .emotic_schema import as_records, resolve_emotic_image_path
from .emotieff_fusion import calibration
from .emotieff_stability import SEEDS, cached_inputs
from .emotieff_transfer import DIMENSION, MODEL, EmotiEffEncoder, paired_a22_scores, ranked_metrics
from .emotions import CLASS_TO_INDEX, EMOTION_CLASSES, hedef_siniflar
from .face_control import digest
from .face_prepare import SETTINGS, YUNET_SHA, image_bytes, sha
from .train import BestValidation, load_checkpoint, make_optimizer, make_split_loader, save_checkpoint, write_json
from .training_protocol import seed_everything
from .transfer_stability import read_json


def encode_additions(artifacts, base, protocol, entries):
    import cv2 as cv
    from scipy.io import loadmat

    summary, blocked_hashes, blocked_paths, _, old_crops = inventory(artifacts)
    root = Path(summary["dataset_root"]).resolve()
    annotation = root / "Annotations/Annotations.mat"
    model = artifacts / "A30/detector/yunet.onnx"
    if sha(annotation) != summary["annotation_sha256_before"] or sha(model) != YUNET_SHA:
        raise ValueError("Original annotation or detector checksum differs")
    cv.setNumThreads(2)
    detector = cv.FaceDetectorYN.create(str(model), "", (320, 320), SETTINGS["confidence"], SETTINGS["nms"], 5000,
                                       cv.dnn.DNN_BACKEND_OPENCV, cv.dnn.DNN_TARGET_CPU)
    raw = loadmat(annotation, variable_names=("train",), simplify_cells=True, appendmat=False)
    images = as_records(raw["train"], "train")
    encoder = EmotiEffEncoder(base / f"{MODEL}.onnx", protocol["features"]["weight_sha256"])
    if any(protocol["features"].get(k) != v for k, v in encoder.config.items()):
        raise ValueError("Extraction configuration differs from the original feature cache")

    features, batch = [], []
    for entry in entries:
        split, image_id, person_id = entry["sample_id"].split(":")
        if split != "train" or entry["split"] != split:
            raise ValueError("Feature extraction is train-only")
        record = images[int(image_id)]
        path = resolve_emotic_image_path(root, record.get("folder", ""), record["filename"])
        if (path.relative_to(root).as_posix() != entry["image_path"] or entry["image_path"] in blocked_paths
                or entry["image_hash"] in blocked_hashes):
            raise ValueError("New face path conflicts with the training provenance")
        source = path.read_bytes()
        if digest(source) != entry["image_hash"]:
            raise ValueError("New face source checksum differs")
        with Image.open(BytesIO(source)) as original:
            image = original.convert("RGB")
        people = [extract_train_person(person) for person in as_records(record["person"], "person")]
        boxes = [bounds(person["bbox"], image.size) for person in people]
        person_id = int(person_id)
        box = boxes[person_id]
        labels = hedef_siniflar(people[person_id]["categories"])
        if box != tuple(entry["bbox"]) or len(labels) < 2 or list(labels) != entry["targets"]:
            raise ValueError("New face annotation differs from the original training record")
        neighbors = sorted({other for other in boxes if other is not None and other != box})
        status, aligned = aligned_face(image, box, neighbors, detector, cv)
        checksum = digest(image_bytes(aligned)) if aligned is not None else None
        if status != "accepted" or checksum != entry["crop_sha"] or checksum in old_crops:
            raise ValueError(f"Aligned crop differs or repeats: {entry['sample_id']}")
        old_crops.add(checksum)
        batch.append(aligned)
        if len(batch) == 16:
            features.append(encoder.encode(batch))
            batch.clear()
    if batch:
        features.append(encoder.encode(batch))
    print(f"Extracted {len(entries)} verified new training faces.", flush=True)
    return np.concatenate(features)


def new_features(artifacts, base, protocol, entries, output):
    cache = output / "additional_features.npy"
    metadata = output / "additional_features.json"
    provenance = {"source_cache_sha256": protocol["feature_db_sha"], "encoder": protocol["features"],
                  "entries_sha256": digest(json.dumps(entries, sort_keys=True).encode())}
    if metadata.exists():
        if read_json(metadata) != (provenance | {"sha256": sha(cache)}):
            raise ValueError("Additional feature cache provenance differs")
        values = np.load(cache, allow_pickle=False)
    else:
        values = encode_additions(artifacts, base, protocol, entries)
        if values.shape != (len(entries), DIMENSION) or values.dtype != np.float32 or not np.isfinite(values).all():
            raise ValueError("Encoder returned invalid embeddings")
        temporary = cache.with_suffix(".tmp")
        with temporary.open("wb") as stream:
            np.save(stream, values, allow_pickle=False)
        temporary.replace(cache)
        write_json(metadata, provenance | {"sha256": sha(cache)})
    if values.shape != (len(entries), DIMENSION) or values.dtype != np.float32 or not np.isfinite(values).all():
        raise ValueError("Additional embeddings are invalid")
    return torch.from_numpy(values)


def evaluate(head, val, labels, face_index, a22):
    with torch.inference_mode():
        sigmoid = head.eval()(val.values).double().sigmoid()
        mass = sigmoid.sum(dim=1)
        normalized = sigmoid / mass[:, None]
        fusion = .75 * normalized + .25 * a22[face_index]
        full = a22.clone()
        full[face_index] = fusion
    return {
        "same_faces": ranked_metrics(val.labels, fusion),
        "full_validation": ranked_metrics(labels, full),
        "face_only": ranked_metrics(val.labels, sigmoid),
        "score_scale": {"sigmoid_mass_mean": float(mass.mean()), "sigmoid_mass_min": float(mass.min()),
                        "sigmoid_mass_max": float(mass.max()),
                        "normalized_face": calibration(val.labels, normalized),
                        "fusion": calibration(val.labels, fusion)},
    }


def fit(folder, snapshot, dataset, weights, validate):
    config = TrainingConfig(seed=snapshot["seed"], batch_size=32, num_workers=0, epochs=10)
    seed_everything(config.seed)
    head = torch.nn.Linear(DIMENSION, len(EMOTION_CLASSES))
    optimizer = make_optimizer(head, config)
    loader = make_split_loader(dataset, config, "train")
    criterion = torch.nn.BCEWithLogitsLoss(pos_weight=weights)
    selection, history = BestValidation(3, .0001), []
    folder.mkdir(parents=True, exist_ok=True)
    checkpoint = folder / "best_model.pt"
    for epoch in range(1, config.epochs + 1):
        head.train()
        train_loss = 0.
        for features, labels in loader:
            optimizer.zero_grad(set_to_none=True)
            loss = criterion(head(features), labels)
            loss.backward()
            optimizer.step()
            train_loss += float(loss.detach()) * len(labels)
        metrics = validate(head)
        score = metrics["same_faces"]["macro_top2_recall"]
        best, stop = selection.update(score)
        history.append({"epoch": epoch, "train_loss": train_loss / len(dataset), "face_macro_top2_recall": score})
        if best:
            save_checkpoint(checkpoint, head, epoch, metrics["same_faces"]["macro_f1"], snapshot)
        write_json(folder / "history.json", history)
        if stop:
            break
    best = load_checkpoint(checkpoint, head, "cpu")
    return validate(head) | {"best_epoch": best["epoch"], "epochs": len(history),
                             "checkpoint_sha256": sha(checkpoint), "protocol": snapshot}


def run(artifacts, seeds):
    torch.set_num_threads(4)
    base = artifacts / "emotieff_transfer"
    output = base / "multilabel_pilot"
    output.mkdir(exist_ok=True)
    manifest = base / "minority_balance/multilabel_face_train.json"
    entries = read_json(manifest)
    old = [row for row in entries if row["feature_source"] == "existing_cache"]
    additions = [row for row in entries if row["feature_source"] == "pending_extraction"]
    if (len(entries) != 3833 or len(old) != 3676 or len(additions) != 157
            or not all(row["split"] == "train" and row["sample_id"].startswith("train:") for row in entries)
            or len({row["sample_id"] for row in entries}) != len(entries)):
        raise ValueError("Pilot training IDs or counts differ")
    original = read_json(base / "result.json")
    fusion = read_json(base / "fusion/result.json")
    protocol = original["protocol"]
    train, val, rows = cached_inputs(artifacts, base, protocol)
    train_crops = {i: h for i, split, _, status, h in rows if split == "train" and status == "accepted"}
    if [(row["sample_id"], row["targets"], row["crop_sha"]) for row in old] != [
        (i, [EMOTION_CLASSES[label]], train_crops[i]) for i, label in zip(train.ids, train.labels.tolist(), strict=True)
    ]:
        raise ValueError("Existing feature identities or targets differ")
    identities, labels, face_index, a22 = paired_a22_scores(
        artifacts, rows, val, protocol["features"]["face_provenance"]["manifest_sha256"])
    if (val.ids != fusion["face_val_ids"] or list(identities) != fusion["full_val_ids"]
            or fusion["cache_sha256"] != protocol["feature_db_sha"]
            or fusion["class_order"] != list(EMOTION_CLASSES) or fusion["a22_seed"] != 42):
        raise ValueError("Pilot validation differs from mobile fusion")
    positives = torch.nn.functional.one_hot(train.labels, len(EMOTION_CLASSES)).float()
    counts = positives.sum(dim=0)
    weights = ((len(train) - counts) / counts).sqrt().clamp(.5, 6.)
    additional = new_features(artifacts, base, protocol, additions, output)
    targets = torch.zeros((len(additions), len(EMOTION_CLASSES)))
    for i, row in enumerate(additions):
        targets[i, [CLASS_TO_INDEX[label] for label in row["targets"]]] = 1.
    datasets = {"single": TensorDataset(train.values, positives),
                "expanded": TensorDataset(torch.cat((train.values, additional)), torch.cat((positives, targets)))}
    for seed in seeds:
        for method, dataset in datasets.items():
            target = output / f"seed_{seed}" / method
            snapshot = {
                "seed": seed, "training_rows": len(dataset), "method": method, "head": f"linear_{DIMENSION}_to_7",
                "loss": "BCEWithLogitsLoss", "lr": .001, "weight_decay": .0001, "optimizer": "AdamW",
                "batch_size": 32, "max_epochs": 10, "patience": 3, "min_delta": .0001,
                "selection_metric": "face_subset_fusion_macro_top2_recall", "score_mapping": "sigmoid_l1",
                "class_order": EMOTION_CLASSES, "pos_weights": weights.tolist(),
                "train_positive_counts": dict(zip(EMOTION_CLASSES, dataset.tensors[1].sum(dim=0).int().tolist())),
                "training_manifest_sha256": sha(manifest), "old_cache_sha256": protocol["feature_db_sha"],
                "additional_cache_sha256": sha(output / "additional_features.npy") if method == "expanded" else None,
            }
            result = fit(target, snapshot, dataset, weights, lambda head: evaluate(head, val, labels, face_index, a22))
            write_json(target / "result.json", result | {"test_evaluations": 0})
            print(seed, method, "epoch", result["best_epoch"], "full macro top-2",
                  result["full_validation"]["macro_top2_recall"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=Path("ml/artifacts"))
    parser.add_argument("--seeds", nargs="+", type=int, choices=SEEDS, default=[42])
    args = parser.parse_args()
    run(args.artifacts, args.seeds)
