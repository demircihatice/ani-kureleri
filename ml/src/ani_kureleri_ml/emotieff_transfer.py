"""Frozen EmotiEffLib B0 features and a project-owned EMOTIC head, train/val only."""
import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3

import numpy as np
import torch

from .config import TrainingConfig
from .emotions import CLASS_TO_INDEX, EMOTION_CLASSES
from .face_control import Features, accepted_identities, digest, feature_cache, fit_feature_head
from .face_prepare import STATUSES, sha
from .inference import A22_SHA256
from .metrics import classification_metrics
from .train import load_checkpoint, make_optimizer, make_split_loader, write_json
from .training_protocol import make_loss, seed_everything
from .transfer_stability import load_inputs as load_libreface_inputs, read_json


DIMENSION = 1280
MODEL = "enet_b0_8_best_vgaf"
FACE_COUNTS = {"train": 3676, "val": 1017}
SPLIT_COUNTS = {"train": 6366, "val": 2106}


def extract_encoder_graph(weights, expected_sha):
    """Extract the upstream graph through the input of its FER classifier."""
    import onnx
    from onnx.utils import Extractor

    data = weights.read_bytes()
    if digest(data) != expected_sha:
        raise ValueError("EmotiEffLib ONNX SHA-256 mismatch")
    model = onnx.load_model_from_string(data)
    if (len(model.graph.input) != 1 or len(model.graph.output) != 1
            or model.graph.input[0].name != "input" or not model.graph.node):
        raise ValueError("Unexpected EmotiEffLib ONNX interface")
    head = model.graph.node[-1]
    if head.op_type != "Gemm" or len(head.input) != 3 or list(head.output) != [model.graph.output[0].name]:
        raise ValueError("Expected a terminal eight-class FER classifier")
    features, weight, bias = head.input
    tensors = {tensor.name: tuple(tensor.dims) for tensor in model.graph.initializer}
    if tensors.get(weight) != (8, DIMENSION) or tensors.get(bias) != (8,):
        raise ValueError("Unexpected EfficientNet-B0 feature dimension")
    source = model.graph.input[0]
    batch = source.type.tensor_type.shape.dim[0]
    batch_size = batch.dim_value or batch.dim_param or None
    if batch.dim_value not in (0, 1):
        raise ValueError("Only dynamic or single-image ONNX batches are supported")
    if not any(tensor.name == features for tensor in model.graph.value_info):
        model.graph.value_info.append(
            onnx.helper.make_tensor_value_info(features, onnx.TensorProto.FLOAT, [batch_size, DIMENSION])
        )
    encoder = Extractor(model).extract_model([source.name], [features])
    if {weight, bias} & {tensor.name for tensor in encoder.graph.initializer}:
        raise ValueError("FER classifier weights remain in the extracted graph")
    onnx.checker.check_model(encoder)
    return encoder, features


class EmotiEffEncoder:
    """Run only the upstream ONNX graph through the input of its FER classifier."""

    def __init__(self, weights, expected_sha):
        import onnx
        import onnxruntime as ort

        encoder, features = extract_encoder_graph(weights, expected_sha)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            encoder.SerializeToString(), options, providers=["CPUExecutionProvider"],
        )
        input_meta, output_meta = self.session.get_inputs()[0], self.session.get_outputs()[0]
        if (input_meta.shape[1:] != [3, 224, 224] or output_meta.shape[1:] != [DIMENSION]
                or input_meta.type != "tensor(float)" or output_meta.type != "tensor(float)"):
            raise ValueError("Expected aligned RGB 224×224 and float32 B0 features")
        self.output = features
        self.single_image = input_meta.shape[0] == 1
        self.mean = np.array([.485, .456, .406], dtype=np.float64)
        self.std = np.array([.229, .224, .225], dtype=np.float64)
        self.config = {
            "encoder": MODEL, "weight_sha256": expected_sha, "output": features,
            "aligned_rgb_size": 224, "mean": self.mean.tolist(), "std": self.std.tolist(),
            "onnxruntime": ort.__version__, "onnx": onnx.__version__,
        }

    def encode(self, images):
        if any(image.mode != "RGB" or image.size != (224, 224) for image in images):
            raise ValueError("Expected the existing YuNet aligned 224×224 RGB crops")
        rgb = np.stack([np.asarray(image) for image in images]) / 255.0
        batch = np.ascontiguousarray(((rgb - self.mean) / self.std).transpose(0, 3, 1, 2), dtype=np.float32)
        if self.single_image:
            return np.concatenate([self.session.run([self.output], {"input": image[None]})[0] for image in batch])
        return self.session.run([self.output], {"input": batch})[0]


def extract(artifacts, output, weights, expected_sha):
    prepared = artifacts / "A30/prepared"
    manifest = artifacts / "A20/emotic_clean_manifest.jsonl"
    reference = read_json(artifacts / "A30.4/result.json")["protocol"]["features"]
    coverage = read_json(prepared / "coverage.json")
    with closing(sqlite3.connect((prepared / "faces.sqlite").resolve().as_uri() + "?mode=ro", uri=True)) as db:
        provenance = json.loads(db.execute("SELECT value FROM provenance WHERE id=1").fetchone()[0])
        rows = db.execute(
            "SELECT sample_id,split,label,status,crop_sha FROM faces "
            "WHERE split IN ('train','val') ORDER BY split,sample_id"
        ).fetchall()
        identities = accepted_identities(rows)
        if (coverage["pilot"] or coverage["split_sizes"] != SPLIT_COUNTS
                or any(coverage.get(key) != value for key, value in provenance.items())
                or provenance != reference["face_provenance"] or provenance["manifest_sha256"] != sha(manifest)
                or Counter(split for _, split, *_ in rows) != SPLIT_COUNTS
                or any(label not in EMOTION_CLASSES or status not in STATUSES
                       or bool(crop) != (status == "accepted") for _, _, label, status, crop in rows)
                or Counter(split for split, *_ in identities) != FACE_COUNTS
                or digest(json.dumps(identities).encode()) != reference["sample_order_sha256"]):
            raise ValueError("Prepared YuNet faces do not match the A20/A30 paired splits")
        encoder = EmotiEffEncoder(weights, expected_sha)
        output.mkdir(parents=True, exist_ok=True)
        cached = feature_cache(db, rows, encoder, output, provenance, dimension=DIMENSION)
    return (rows, cached) if cached is not None else None


def ranked_metrics(labels, scores):
    scores = torch.as_tensor(scores)
    if scores.shape != (len(labels), len(EMOTION_CLASSES)) or not torch.isfinite(scores).all():
        raise ValueError("Expected seven finite scores per validation sample")
    ranking = scores.argsort(dim=1, descending=True, stable=True)
    hits = (ranking[:, :2] == labels[:, None]).any(1)
    result = classification_metrics(labels, ranking[:, 0])
    for index, emotion in enumerate(EMOTION_CLASSES):
        mask = labels == index
        result["per_class"][emotion]["top2_recall"] = float(hits[mask].double().mean()) if mask.any() else 0.
    shame_rows = ranking[labels == CLASS_TO_INDEX["shame"], :2]
    return result | {
        "top2_accuracy": float(hits.double().mean()),
        "macro_top2_recall": sum(row["top2_recall"] for row in result["per_class"].values()) / len(EMOTION_CLASSES),
        "shame_top2_candidates": {
            emotion: int((shame_rows == index).sum()) for index, emotion in enumerate(EMOTION_CLASSES)
        },
        "samples": len(labels),
    }


def person_scores(records, labels):
    indexed = {row["sample_id"]: row for row in records}
    if len(indexed) != len(records) or {i: row["true_label"] for i, row in indexed.items()} != labels:
        raise ValueError("Person baseline validation IDs or labels differ")
    values = torch.tensor([indexed[i]["probabilities"] for i in labels], dtype=torch.float64)
    if (values.shape != (len(labels), len(EMOTION_CLASSES)) or not torch.isfinite(values).all()
            or (values < 0).any() or not torch.allclose(values.sum(1), torch.ones(len(labels), dtype=torch.float64))
            or [EMOTION_CLASSES[i] for i in values.argmax(1)] != [indexed[i]["prediction"] for i in labels]):
        raise ValueError("Person baseline scores are invalid")
    return values


def a29_scores(artifacts, dataset_root, labels, manifest_sha):
    from .clean_dataset import CleanManifestDataset
    from .input_model import create_input_model
    from .validation_errors import infer_validation, load_validation_records, make_validation_loader

    folder = artifacts / "A29"
    checkpoint, reference = folder / "best_model.pt", read_json(folder / "result.json")
    if sha(checkpoint) != reference["checkpoint_sha256"]:
        raise ValueError("A29 checkpoint digest differs")
    model = create_input_model(mode="person", pretrained=False, freeze_backbone=True)
    config = load_checkpoint(checkpoint, model, "cpu")["config"]
    if config["manifest_sha256"] != manifest_sha or config["experiment"] != "A29_balanced_seed42":
        raise ValueError("A29 experiment or validation provenance differs")
    manifest = artifacts / "A20/emotic_clean_manifest.jsonl"
    records = load_validation_records(dataset_root, manifest)
    if {row.sample_id: row.label for row in records} != labels:
        raise ValueError("A29 validation manifest differs from the paired validation IDs")
    dataset = CleanManifestDataset(dataset_root, manifest, "val", _records=records)
    return person_scores(infer_validation(model, make_validation_loader(dataset), "cpu"), labels), reference


def paired_a22_scores(artifacts, face_rows, val, manifest_sha):
    labels = {i: label for i, split, label, _, _ in face_rows if split == "val"}
    all_labels = torch.tensor([CLASS_TO_INDEX[label] for label in labels.values()])
    index = {identity: i for i, identity in enumerate(labels)}
    face_index = torch.tensor([index[identity] for identity in val.ids])
    if not torch.equal(all_labels[face_index], val.labels):
        raise ValueError("Face validation labels differ from full validation")
    a26 = read_json(artifacts / "A26/config.json")
    if (a26["class_order"] != list(EMOTION_CLASSES) or a26["split"] != "val"
            or a26["manifest_sha256"] != manifest_sha
            or a26["checkpoint_sha256"]["42"] != A22_SHA256):
        raise ValueError("A22 predictions do not match the validation manifest")
    a22 = person_scores(read_json(artifacts / "A26/seed_42_predictions.json"), labels)
    baseline = read_json(artifacts / "A22/final_validation.json")
    if (baseline["class_order"] != list(EMOTION_CLASSES)
            or ranked_metrics(all_labels, a22)["confusion_matrix"] != baseline["confusion_matrix"]):
        raise ValueError("A22 cached scores do not reproduce the reference validation")
    return labels, all_labels, face_index, a22


def compare(artifacts, face_rows, val, scores, manifest_sha, dataset_root, *, analyze_overlap=False):
    labels, all_labels, face_index, a22 = paired_a22_scores(artifacts, face_rows, val, manifest_sha)

    reference = read_json(artifacts / "A30.4/result.json")
    _, libre_val, _ = load_libreface_inputs(artifacts, reference)
    checkpoint = artifacts / "A30.4/best_model.pt"
    if (libre_val.ids != val.ids or not torch.equal(libre_val.labels, val.labels)
            or sha(checkpoint) != reference["best_checkpoint_sha256"]):
        raise ValueError("LibreFace weights or paired face IDs differ")
    libre_head = torch.nn.Linear(512, len(EMOTION_CLASSES))
    if load_checkpoint(checkpoint, libre_head, "cpu")["config"] != reference["protocol"]:
        raise ValueError("LibreFace checkpoint protocol differs")
    with torch.inference_mode():
        libre = libre_head.eval()(libre_val.values)

    def hybrid(face_scores):
        combined = a22.clone()
        combined[face_index] = face_scores.double()
        return ranked_metrics(all_labels, combined)

    comparison = {
        "same_faces": {"a22": ranked_metrics(val.labels, a22[face_index]),
                       "libreface": ranked_metrics(val.labels, libre),
                       "emotiefflib_head": ranked_metrics(val.labels, scores)},
        "full_validation": {"a22": ranked_metrics(all_labels, a22),
                            "libreface_with_a22_fallback": hybrid(libre),
                            "emotiefflib_with_a22_fallback": hybrid(scores)},
        "face_val_ids": val.ids, "full_val_ids": list(labels),
    }
    if analyze_overlap:
        person = a22[face_index]
        overlap = {}
        for k in (1, 2):
            person_ok = (person.argsort(dim=1, descending=True, stable=True)[:, :k] == val.labels[:, None]).any(1)
            face_ok = (scores.argsort(dim=1, descending=True, stable=True)[:, :k] == val.labels[:, None]).any(1)
            overlap[f"top{k}"] = {
                "both": int((person_ok & face_ok).sum()),
                "person_only": int((person_ok & ~face_ok).sum()),
                "face_only": int((face_ok & ~person_ok).sum()),
                "neither": int((~person_ok & ~face_ok).sum()),
                "shame_person_only": int((person_ok & ~face_ok & (val.labels == CLASS_TO_INDEX["shame"])).sum()),
            }
        comparison["face_overlap_with_a22"] = overlap
    if dataset_root is not None:
        a29, reference = a29_scores(artifacts, dataset_root, labels, manifest_sha)
        full = ranked_metrics(all_labels, a29)
        if full["confusion_matrix"] != reference["validation"]["confusion_matrix"]:
            raise ValueError("A29 scores do not reproduce the reference validation")
        comparison["same_faces"]["a29"] = ranked_metrics(val.labels, a29[face_index])
        comparison["full_validation"]["a29"] = full
    return comparison


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=Path("ml/artifacts"))
    parser.add_argument("--weights", type=Path, required=True, help="Local official B0 ONNX")
    parser.add_argument("--sha256", required=True, help="Expected SHA-256 of the approved ONNX file")
    parser.add_argument("--fit", action="store_true", help="Train the new head and compare validation scores")
    parser.add_argument("--class-weighting", choices=("inverse_sqrt", "effective_number"), default="inverse_sqrt")
    parser.add_argument("--dataset-root", type=Path, help="Optional existing EMOTIC root for A29 validation inference")
    args = parser.parse_args(argv)
    if len(args.sha256) != 64 or any(c not in "0123456789abcdef" for c in args.sha256.lower()):
        parser.error("--sha256 must be a 64-digit hex digest")
    cache = args.artifacts / "emotieff_transfer"
    torch.set_num_threads(4)
    extracted = extract(args.artifacts, cache, args.weights, args.sha256.lower())
    if extracted is None or not args.fit:
        return
    face_rows, (rows, provenance, feature_seconds) = extracted
    train, val = (Features(rows, split, dimension=DIMENSION) for split in ("train", "val"))
    counts = {label: int((train.labels == i).sum()) for i, label in enumerate(EMOTION_CLASSES)}
    config = TrainingConfig(seed=42, batch_size=32, num_workers=0, epochs=10, class_weighting=args.class_weighting)
    seed_everything(config.seed)
    head = torch.nn.Linear(DIMENSION, len(EMOTION_CLASSES))
    loaders = [make_split_loader(dataset, config, dataset.split) for dataset in (train, val)]
    loss = make_loss(config, counts)
    snapshot = {
        "seed": config.seed, "batch_size": config.batch_size, "num_workers": config.num_workers,
        "optimizer": "AdamW", "lr": config.learning_rate, "wd": config.weight_decay,
        "max_epochs": config.epochs, "patience": 3, "min_delta": .0001, "selection": config.selection_metric,
        "head": f"linear_{DIMENSION}_to_7", "class_weighting": config.class_weighting,
        "train_counts": counts, "class_weights": loss.weight.tolist(), "features": provenance,
        "feature_db_sha": sha(cache / "features.sqlite"),
    }
    output = cache
    if config.class_weighting == "effective_number":
        output = cache / "effective_number"
        output.mkdir(exist_ok=True)
        snapshot["effective_number_beta"] = config.effective_number_beta
    fitted = fit_feature_head(output, snapshot, config, head, make_optimizer(head, config), loaders, loss)
    if fitted is None:
        return
    best, _, history, _ = fitted
    chosen = load_checkpoint(best, head, "cpu")
    if chosen["config"] != snapshot:
        raise ValueError("EmotiEffLib head checkpoint protocol differs")
    with torch.inference_mode():
        scores = head.eval()(val.values)
    metrics = compare(args.artifacts, face_rows, val, scores,
                      provenance["face_provenance"]["manifest_sha256"], args.dataset_root)
    write_json(output / "result.json", {
        **metrics, "protocol": snapshot, "best_epoch": chosen["epoch"], "epochs": len(history),
        "feature_seconds": feature_seconds, "best_checkpoint_sha256": sha(best),
        "test_evaluations": 0,
    })


if __name__ == "__main__":
    main()
