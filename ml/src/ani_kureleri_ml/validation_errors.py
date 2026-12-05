"""A26 validation-only predictions and descriptive error analysis. No training APIs."""
import argparse
from collections import Counter
import csv
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps
import torch
from torch.utils.data import DataLoader

from .clean_dataset import CleanManifestDataset, CleanRecord, load_person_context
from .config import GoruntuAyarlari
from .dataset import resolve_image_path
from .dataset_audit import image_sha256
from .emotic import parse_bbox
from .emotic_schema import parse_image_size
from .emotions import EMOTION_CLASSES, CLASS_TO_INDEX
from .input_model import create_input_model
from .metrics import classification_metrics
from .train import load_checkpoint, write_json, environment
from .train_seeds import SEEDS


MINORITY_CLASSES = tuple(name for name in EMOTION_CLASSES if name != "joy")


def load_validation_records(root, manifest):
    """Scan split field, parse only val rows. Never resolve/open train/test images."""
    root, manifest = Path(root).resolve(), Path(manifest)
    if manifest.suffix.lower() != ".jsonl":
        raise ValueError("A26 yalnız A20 clean JSONL kullanır.")
    records, identities, image_hashes = [], set(), {}
    with manifest.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            if not isinstance(row, dict) or row.get("split") not in ("train", "val", "test"):
                raise ValueError("Manifest split geçersiz.")
            if row["split"] != "val":
                continue
            path = resolve_image_path(root, row["image_path"])
            size = parse_image_size(row.get("image_size"))
            bbox = parse_bbox(row.get("cleaned_bbox"), size)
            identity, digest = row.get("sample_id"), row.get("image_hash")
            if (row.get("label") not in EMOTION_CLASSES or not identity or identity in identities
                    or not isinstance(digest, str) or len(digest) != 64
                    or any(char not in "0123456789abcdef" for char in digest)
                    or bbox != parse_bbox(row.get("bbox"), size) or size is None
                    or math.floor(bbox[2]) <= math.ceil(bbox[0]) or math.floor(bbox[3]) <= math.ceil(bbox[1])):
                raise ValueError("A26 validation kimlik/etiket/hash/bbox geçersiz.")
            relative = path.relative_to(root).as_posix()
            parts = path.relative_to(root).parts
            if len(parts) < 3 or parts[0] != "emotic" or parts[1] != row.get("source"):
                raise ValueError("Validation source/path uyuşmuyor.")
            if path in image_hashes and image_hashes[path] != digest:
                raise ValueError("Aynı validation image farklı hash içeriyor.")
            image_hashes[path] = digest
            identities.add(identity)
            original = row.get("original_bbox")
            records.append(CleanRecord(path, relative, digest, bbox, row["label"], "val",
                row["source"], identity, tuple(original) if original is not None else None, size))
    if not records:
        raise ValueError("Validation manifest boş.")
    return tuple(records)


def make_validation_loader(dataset, batch_size=32):
    if dataset.split != "val":
        raise ValueError("A26 yalnız validation loader kabul eder; train/test yasak.")
    return DataLoader(dataset, batch_size=batch_size, shuffle=False, num_workers=0,
                      generator=torch.Generator().manual_seed(0), drop_last=False)


def verify_inference_metadata(payload, seed, manifest_hash, annotation_hash):
    config = payload["config"]
    training = config["training"]
    normalization = json.loads(json.dumps(asdict(GoruntuAyarlari())))
    # Torch checkpoints preserve tuples; JSON config snapshots store lists.
    recorded_normalization = json.loads(json.dumps(config["normalization"]))
    if (training["seed"] != seed or not training["pretrained"] or not training["freeze_backbone"]
            or training["class_weighting"] != "inverse_sqrt" or training["batch_size"] != 32
            or config["manifest_sha256"] != manifest_hash or config["annotation_sha256"] != annotation_hash
            or recorded_normalization != normalization):
        raise ValueError("A26 checkpoint input/training metadata uyuşmuyor.")


def state_digest(model):
    digest = hashlib.sha256()
    for name, value in model.state_dict().items():
        digest.update(name.encode())
        digest.update(value.detach().cpu().contiguous().numpy().tobytes())
    return digest.hexdigest()


def infer_validation(model, loader, device, *, progress=print):
    if loader.dataset.split != "val" or getattr(model, "mode", None) != "person":
        raise ValueError("A26 yalnız val/person inference kabul eder.")
    model.to(device).eval().requires_grad_(False)
    before = state_digest(model)
    predictions, seen = [], set()
    with torch.inference_mode():
        for index, batch in enumerate(loader, 1):
            if set(batch["split"]) != {"val"}:
                raise ValueError("A26 batch train/test örneği içeriyor.")
            person = batch["person"].to(device)
            if not torch.isfinite(person).all():
                raise ValueError("Validation input NaN/Inf.")
            logits = model(person)
            if logits.shape != (len(batch["label"]), len(EMOTION_CLASSES)) or not torch.isfinite(logits).all():
                raise ValueError("Validation logits geçersiz.")
            probabilities = logits.float().softmax(dim=1).cpu()
            confidence, predicted = probabilities.max(1)
            for offset, identity in enumerate(batch["sample_id"]):
                if identity in seen:
                    raise ValueError("Validation örneği tekrarlandı.")
                seen.add(identity)
                label = int(batch["label"][offset])
                if not 0 <= label < len(EMOTION_CLASSES):
                    raise ValueError("Validation label index geçersiz.")
                predictions.append({"sample_id": identity, "true_label": EMOTION_CLASSES[label],
                    "prediction": EMOTION_CLASSES[int(predicted[offset])],
                    "confidence": float(confidence[offset]), "probabilities": probabilities[offset].tolist()})
            if index == 1 or index % 25 == 0 or index == len(loader):
                progress(f"validation inference: batch {index}/{len(loader)}, sample {len(predictions)}")
    if len(predictions) != len(loader.dataset) or state_digest(model) != before:
        raise ValueError("A26 sample count veya model state değişmiş.")
    return predictions


def descriptive(values):
    if not values:
        return {"n": 0, "mean": None, "median": None, "q25": None, "q75": None}
    array = np.asarray(values, dtype=np.float64)
    if not np.isfinite(array).all():
        raise ValueError("Descriptive values finite olmalı.")
    q25, median, q75 = np.quantile(array, [.25, .5, .75], method="linear")
    return {"n": len(values), "mean": float(array.mean()), "median": float(median),
            "q25": float(q25), "q75": float(q75)}


def align_predictions(records, by_seed):
    if set(by_seed) != set(SEEDS):
        raise ValueError("Üç seed gerekli.")
    identities = [record.sample_id for record in records]
    if len(set(identities)) != len(identities) or any(record.split != "val" for record in records):
        raise ValueError("A26 kayıtları benzersiz validation örnekleri olmalı.")
    for seed in SEEDS:
        if [row["sample_id"] for row in by_seed[seed]] != identities:
            raise ValueError("Seed sample hizası/sayısı farklı.")
    rows = []
    for index, record in enumerate(records):
        predictions = {}
        for seed in SEEDS:
            result = by_seed[seed][index]
            probs = result["probabilities"]
            if (result["true_label"] != record.label or result["prediction"] not in EMOTION_CLASSES
                    or not math.isfinite(result["confidence"]) or not 0 <= result["confidence"] <= 1
                    or len(probs) != len(EMOTION_CLASSES) or not all(math.isfinite(p) and 0 <= p <= 1 for p in probs)
                    or abs(sum(probs) - 1) > 1e-5 or abs(max(probs) - result["confidence"]) > 1e-7
                    or EMOTION_CLASSES[max(range(len(probs)), key=probs.__getitem__)] != result["prediction"]):
                raise ValueError("A26 prediction/probability/label uyuşmuyor.")
            predictions[str(seed)] = result
        votes = Counter(result["prediction"] for result in predictions.values())
        majority, count = votes.most_common(1)[0]
        correct_count = sum(result["prediction"] == record.label for result in predictions.values())
        x1, y1, x2, y2 = record.bbox
        width, height = record.image_size
        rows.append({"sample_id": record.sample_id, "image_path": record.relative_path,
            "image_hash": record.image_hash, "source": record.source, "true_label": record.label,
            "bbox": list(record.bbox), "original_bbox": list(record.original_bbox) if record.original_bbox else None,
            "image_size": [width, height], "crop_size": [math.floor(x2)-math.ceil(x1), math.floor(y2)-math.ceil(y1)],
            "bbox_area_ratio": (x2-x1)*(y2-y1)/(width*height), "seed_predictions": predictions,
            "correct_count": correct_count, "unique_predictions": len(votes),
            "majority_prediction": majority if count >= 2 else None,
            "consensus_status": "no_consensus" if count < 2 else "correct_consensus" if majority == record.label else "wrong_consensus"})
    return rows


def analyze_rows(rows, high_confidence=.9):
    if not rows or not 0 <= high_confidence <= 1:
        raise ValueError("A26 rows/threshold geçersiz.")
    confusions, confidence = {}, {}
    all_correct, all_wrong, minority_correct, minority_wrong, minority_high = [], [], [], [], []
    for seed in SEEDS:
        key = str(seed)
        metrics = classification_metrics([CLASS_TO_INDEX[row["true_label"]] for row in rows],
            [CLASS_TO_INDEX[row["seed_predictions"][key]["prediction"]] for row in rows])
        matrix = metrics["confusion_matrix"]
        classes = {}
        normalized = []
        for index, label in enumerate(EMOTION_CLASSES):
            support = sum(matrix[index])
            normalized.append([100*value/support if support else 0. for value in matrix[index]])
            wrong = sorted((j for j in range(len(EMOTION_CLASSES)) if j != index and matrix[index][j]),
                           key=lambda j: (-matrix[index][j], j))[:3]
            selected = [row for row in rows if row["true_label"] == label]
            correct = [row["seed_predictions"][key]["confidence"] for row in selected
                       if row["seed_predictions"][key]["prediction"] == label]
            incorrect = [row["seed_predictions"][key]["confidence"] for row in selected
                         if row["seed_predictions"][key]["prediction"] != label]
            classes[label] = {"support": support, "correct": matrix[index][index],
                "top_wrong": [{"prediction": EMOTION_CLASSES[j], "count": matrix[index][j],
                               "percentage": 100*matrix[index][j]/support} for j in wrong],
                "predicted_distribution": dict(zip(EMOTION_CLASSES, matrix[index])),
                "joy_prediction_count": matrix[index][CLASS_TO_INDEX["joy"]],
                "joy_prediction_percentage": 100*matrix[index][CLASS_TO_INDEX["joy"]]/support if support else None,
                "correct_confidence": descriptive(correct), "incorrect_confidence": descriptive(incorrect),
                "high_confidence_error_count": sum(value >= high_confidence for value in incorrect)}
            all_correct.extend(correct)
            all_wrong.extend(incorrect)
            if label in MINORITY_CLASSES:
                minority_correct.extend(correct)
                minority_wrong.extend(incorrect)
        confusions[key] = {"class_order": list(EMOTION_CLASSES), "counts": matrix,
            "row_normalized_percentages": normalized, "classes": classes, "metrics": metrics}
        correct = [row["seed_predictions"][key]["confidence"] for row in rows
                   if row["seed_predictions"][key]["prediction"] == row["true_label"]]
        wrong = [row["seed_predictions"][key]["confidence"] for row in rows
                 if row["seed_predictions"][key]["prediction"] != row["true_label"]]
        confidence[key] = {"correct": descriptive(correct), "incorrect": descriptive(wrong),
            "per_class": {label: {name: classes[label][name] for name in (
                "correct_confidence", "incorrect_confidence", "high_confidence_error_count")} for label in EMOTION_CLASSES}}
        for row in rows:
            prediction = row["seed_predictions"][key]
            if (row["true_label"] in MINORITY_CLASSES and prediction["prediction"] != row["true_label"]
                    and prediction["confidence"] >= high_confidence):
                minority_high.append({"seed": seed, "sample_id": row["sample_id"], "true_label": row["true_label"],
                    "prediction": prediction["prediction"], "confidence": prediction["confidence"]})
    agreement, consensus, bbox = {}, {}, {}
    for label in EMOTION_CLASSES:
        selected = [row for row in rows if row["true_label"] == label]
        n = len(selected)
        agreement[label] = {"support": n,
            "correct_count": {str(k): sum(row["correct_count"] == k for row in selected) for k in (3, 2, 1, 0)},
            "unique_predictions": {str(k): {"count": sum(row["unique_predictions"] == k for row in selected),
                "percentage": 100*sum(row["unique_predictions"] == k for row in selected)/n if n else None} for k in (1, 2, 3)}}
        consensus[label] = {"support": n, **{name: sum(row["consensus_status"] == name for row in selected)
                                           for name in ("correct_consensus", "wrong_consensus", "no_consensus")}}
        bbox[label] = {"all": descriptive([row["bbox_area_ratio"] for row in selected]),
            "all_wrong": descriptive([row["bbox_area_ratio"] for row in selected if row["correct_count"] == 0]),
            "any_correct": descriptive([row["bbox_area_ratio"] for row in selected if row["correct_count"] > 0]),
            "by_correct_count": {str(k): descriptive([row["bbox_area_ratio"] for row in selected
                                                      if row["correct_count"] == k]) for k in (0, 1, 2, 3)}}
    high_counts = {label: {str(seed): sum(row["true_label"] == label and row["seed"] == seed for row in minority_high)
                          for seed in SEEDS} for label in MINORITY_CLASSES}
    confidence["pooled"] = {"correct": descriptive(all_correct), "incorrect": descriptive(all_wrong),
        "minority_correct": descriptive(minority_correct), "minority_incorrect": descriptive(minority_wrong),
        "unit": "sample-seed decisions, not independent samples", "high_confidence_threshold": high_confidence,
        "threshold_purpose": "descriptive reporting only; no decision/model tuning", "minority_high_confidence_counts": high_counts,
        "minority_high_confidence_total": len(minority_high),
        "top_high_confidence_minority_errors": sorted(minority_high,
            key=lambda row: (-row["confidence"], row["sample_id"], row["seed"]))[:20],
        "calibration_note": "Softmax maximum is not a calibrated probability of correctness."}
    return {"minority_confusions": confusions, "seed_agreement": agreement,
            "consensus_confusion": consensus, "confidence_analysis": confidence,
            "bbox_analysis": {"quantile_method": "linear", "definition": "cleaned xyxy bbox area / original image area",
                              "classes": bbox}}


def select_audit(rows):
    """Deterministic area-rank coverage; selection does not tune models or labels."""
    selected = []
    for label in MINORITY_CLASSES:
        for group, number in (("all_wrong", 10 if label == "shame" else 5), ("any_correct", 3)):
            candidates = sorted((row for row in rows if row["true_label"] == label
                and (row["correct_count"] == 0 if group == "all_wrong" else row["correct_count"] > 0)),
                key=lambda row: (row["bbox_area_ratio"], row["sample_id"]))
            count = min(number, len(candidates))
            if count:
                indices = np.linspace(0, len(candidates)-1, count, dtype=int)
                selected.extend(row | {"audit_group": group} for row in (candidates[int(i)] for i in indices))
    return selected


def save_confusion_images(confusion, output, seed):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    for name, key, normalized in (("counts", "counts", False), ("normalized", "row_normalized_percentages", True)):
        matrix = confusion[key]
        fig, ax = plt.subplots(figsize=(9, 8))
        values = ax.imshow(matrix, cmap="Blues", vmin=0, vmax=100 if normalized else None)
        fig.colorbar(values, ax=ax, label="Row percentage (%)" if normalized else "Sample count")
        ax.set(xticks=range(7), yticks=range(7), xticklabels=EMOTION_CLASSES, yticklabels=EMOTION_CLASSES,
            xlabel="Predicted class", ylabel="True class", title=f"A26 seed {seed} - validation {name}")
        plt.setp(ax.get_xticklabels(), rotation=35, ha="right")
        threshold = 50 if normalized else max(map(max, matrix))/2
        for i, row in enumerate(matrix):
            for j, value in enumerate(row):
                ax.text(j, i, f"{value:.1f}%" if normalized else str(value), ha="center", va="center",
                        color="white" if value > threshold else "black")
        fig.tight_layout()
        fig.savefig(output / f"seed_{seed}_confusion_{name}.png", dpi=180)
        plt.close(fig)


def export_shame_csv(rows, path):
    fields = ["sample_id", "image_path", "bbox", "image_size"]
    for seed in SEEDS:
        fields.extend((f"seed_{seed}_prediction", f"seed_{seed}_confidence"))
    fields += ["majority_prediction", "correct_count", "unique_predictions"]
    with Path(path).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            if row["true_label"] == "shame":
                result = {name: row[name] for name in ("sample_id", "image_path", "correct_count", "unique_predictions")}
                result.update(bbox=json.dumps(row["bbox"]), image_size=json.dumps(row["image_size"]),
                              majority_prediction=row["majority_prediction"] or "no_consensus")
                for seed in SEEDS:
                    prediction = row["seed_predictions"][str(seed)]
                    result.update({f"seed_{seed}_prediction": prediction["prediction"],
                                   f"seed_{seed}_confidence": prediction["confidence"]})
                writer.writerow(result)


def export_visual_audit(selected, records, output):
    output.mkdir(parents=True, exist_ok=True)
    by_id = {record.sample_id: record for record in records}
    font_path = Path("C:/Windows/Fonts/arial.ttf")
    font = ImageFont.truetype(str(font_path), 17) if font_path.is_file() else ImageFont.load_default(size=17)
    title_font = ImageFont.truetype(str(font_path), 24) if font_path.is_file() else ImageFont.load_default(size=24)
    audit_rows = []
    for label in MINORITY_CLASSES:
        group = [row for row in selected if row["true_label"] == label]
        for start in range(0, len(group), 4):
            page = Image.new("RGB", (1120, 970), "white")
            draw = ImageDraw.Draw(page)
            draw.text((18, 12), f"A26 validation audit - dataset label: {label} - page {start//4+1}", fill="black", font=title_font)
            for slot, row in enumerate(group[start:start+4]):
                x, y = (slot % 2)*560, 55+(slot//2)*440
                record = by_id[row["sample_id"]]
                person, context, crop = load_person_context(record)
                token = hashlib.sha256(row["sample_id"].encode()).hexdigest()[:12]
                person.save(output / f"{label}_{token}_person.png")
                context = context.copy()
                box = ImageDraw.Draw(context)
                box.rectangle(record.bbox, outline="#e33d34", width=max(2, round(max(context.size)/200)))
                page.paste(ImageOps.pad(person, (270, 260), color="#eeeeee", method=Image.Resampling.BILINEAR), (x+8, y))
                page.paste(ImageOps.pad(context, (270, 260), color="#eeeeee", method=Image.Resampling.BILINEAR), (x+282, y))
                lines = [f"{row['sample_id']} | {row['audit_group']} | correct {row['correct_count']}/3",
                    f"crop {person.width}x{person.height}px | area {100*row['bbox_area_ratio']:.2f}% | person / context"]
                for seed in SEEDS:
                    prediction = row["seed_predictions"][str(seed)]
                    lines.append(f"seed {seed}: {prediction['prediction']} ({prediction['confidence']:.3f})")
                lines.append(f"majority: {row['majority_prediction'] or 'no consensus'}")
                for line_index, line in enumerate(lines):
                    draw.text((x+10, y+270+line_index*23), line, fill="black", font=font)
                audit_rows.append(row | {"person_crop_file": f"audit/{label}_{token}_person.png",
                    "grid_file": f"audit/{label}_page_{start//4+1}.png", "crop_bbox": list(crop),
                    "visual_review_status": "pending", "visual_categories": [], "visual_notes": ""})
            draw.text((18, 940), "Dataset label is not a visual diagnosis. Inspection only; no annotation changes.", fill="#555555", font=font)
            page.save(output / f"{label}_page_{start//4+1}.png")
    write_json(output.parent / "audit_selection.json", audit_rows)
    return audit_rows


def run_analysis(root, manifest, models, output, *, resume=False, progress=print):
    root, manifest, models, output = [Path(path).resolve() for path in (root, manifest, models, output)]
    if output.is_relative_to(root) or output.is_relative_to(models) or (output.exists() and not resume):
        raise ValueError("A26 output dataset/model dışında yeni bir klasör olmalı.")
    torch.set_num_threads(4)
    descriptor = json.loads((models / "config.json").read_text(encoding="utf-8"))
    aggregate = json.loads((models / "aggregate.json").read_text(encoding="utf-8"))
    manifest_hash, annotation_hash = image_sha256(manifest), image_sha256(root / "Annotations/Annotations.mat")
    if (descriptor["manifest_sha256"] != manifest_hash or descriptor["annotation_sha256"] != annotation_hash
            or aggregate["test_evaluations"] != 0 or aggregate["test_loader_created"]):
        raise ValueError("A26 kaynak data/model provenance uyuşmuyor.")
    records = load_validation_records(root, manifest)
    expected_counts = dict(zip(EMOTION_CLASSES, [19, 40, 1858, 43, 62, 41, 43]))
    if len(records) != 2106 or Counter(record.label for record in records) != expected_counts:
        raise ValueError("A26 validation sample/support sayısı farklı.")
    hashes = {str(seed): image_sha256(models / f"seed_{seed}/best_model.pt") for seed in SEEDS}
    if any(hashes[str(seed)] != aggregate["seeds"][str(seed)]["checkpoint_sha256"] for seed in SEEDS):
        raise ValueError("A25 checkpoint hash değişmiş.")
    config = {"manifest_sha256": manifest_hash, "annotation_sha256": annotation_hash, "checkpoint_sha256": hashes,
        "class_order": list(EMOTION_CLASSES), "split": "val", "samples": 2106, "batch_size": 32,
        "training_performed": False, "test_evaluations": 0, "test_loader_created": False,
        "high_confidence_threshold": .9, "audit_selection": "evenly spaced cleaned-bbox-area ranks within class/correctness group"}
    if output.exists():
        if json.loads((output / "config.json").read_text(encoding="utf-8")) != config:
            raise ValueError("A26 resume config/provenance değişmiş.")
    else:
        output.mkdir(parents=True)
        write_json(output / "config.json", config)
    dataset = CleanManifestDataset(root, manifest, "val", _records=records)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    progress(json.dumps(environment(device), ensure_ascii=False))
    predictions = {}
    for seed in SEEDS:
        cache = output / f"seed_{seed}_predictions.json"
        if resume and cache.is_file():
            predictions[seed] = json.loads(cache.read_text(encoding="utf-8"))
            progress(f"seed {seed}: tamamlanmış validation prediction kaydı yeniden kullanılıyor.")
        else:
            model = create_input_model(mode="person", pretrained=False, freeze_backbone=True)
            payload = load_checkpoint(models / f"seed_{seed}/best_model.pt", model, device)
            verify_inference_metadata(payload, seed, manifest_hash, annotation_hash)
            predictions[seed] = infer_validation(model, make_validation_loader(dataset), device,
                progress=lambda message, seed=seed: progress(f"seed {seed}: {message}"))
            write_json(cache, predictions[seed])
            del model, payload
    rows = align_predictions(records, predictions)
    analysis = analyze_rows(rows)
    for seed in SEEDS:
        expected = json.loads((models / f"seed_{seed}/final_validation.json").read_text(encoding="utf-8"))
        if analysis["minority_confusions"][str(seed)]["counts"] != expected["confusion_matrix"]:
            raise ValueError(f"Seed {seed} validation confusion A25 ile yeniden üretilemedi.")
        write_json(output / f"seed_{seed}_confusion.json", analysis["minority_confusions"][str(seed)])
        save_confusion_images(analysis["minority_confusions"][str(seed)], output, seed)
    for name, value in analysis.items():
        write_json(output / (name + ".json"), value)
    write_json(output / "aligned_predictions.json", rows)
    export_shame_csv(rows, output / "shame_samples.csv")
    audit = export_visual_audit(select_audit(rows), records, output / "audit")
    if (image_sha256(manifest) != manifest_hash or image_sha256(root / "Annotations/Annotations.mat") != annotation_hash
            or any(image_sha256(models / f"seed_{seed}/best_model.pt") != hashes[str(seed)] for seed in SEEDS)):
        raise ValueError("A26 input veya checkpoint değişmiş.")
    result = config | {"environment": environment(device), "inference_seeds": list(SEEDS),
        "a25_confusions_reproduced": True, "inputs_unchanged": True, "models_unchanged": True,
        "audit_samples": len(audit), "created_at_utc": datetime.now(timezone.utc).isoformat()}
    write_json(output / "result.json", result)
    progress(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="A26 minority validation error analysis; NO TRAINING / NO TEST")
    for name in ("root", "manifest", "models", "output-dir"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    def log(message):
        print(message, flush=True)
        if args.output_dir.is_dir():
            with (args.output_dir / "progress.log").open("a", encoding="utf-8") as stream:
                stream.write(str(message) + "\n")
    run_analysis(args.root, args.manifest, args.models, args.output_dir, resume=args.resume, progress=log)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
