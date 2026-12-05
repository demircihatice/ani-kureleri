"""A20 salt okunur EMOTIC analizi ve bağımsız denetlenen JSONL türetimi."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path

from PIL import Image

from .data_quality import (BBOX_REASONS, SPLITS, classify_bbox, clean_rows, duplicate_analysis,
                           class_statistics, majority_baseline, weighting_candidates)
from .dataset import DatasetFormatError, DatasetNotReadyError, resolve_image_path
from .dataset_audit import image_sha256
from .emotions import EMOTION_CLASSES, hedef_siniflar
from .emotic import load_emotic_mat, extract_train_person, extract_eval_person
from .emotic_schema import as_records, parse_image_size, resolve_emotic_image_path


def _image_info(path, *, pixels=False):
    with Image.open(path) as image:
        size = image.size
        image.verify()
    if pixels:
        with Image.open(path) as image:
            image.load()
    return {"image_hash": image_sha256(path), "size": size}


def _image_inventory(paths, workers, progress, *, pixels=False):
    """Her benzersiz dosya bir kez; paralellik yalnız salt okunur I/O içindir."""
    result = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for index, (path, info) in enumerate(zip(paths, pool.map(lambda p: _image_info(p, pixels=pixels), paths)), 1):
            result[path] = info
            if index % 2000 == 0:
                progress(f"Görüntü kontrolü: {index}/{len(paths)}")
    return result


def _write_json(path, value):
    # Sorunlu orijinal bbox metadata'sındaki NaN/Inf JSON standardını bozamaz.
    def safe(v):
        if isinstance(v, float) and not math.isfinite(v):
            return str(v)
        if isinstance(v, dict):
            return {k: safe(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [safe(x) for x in v]
        return v
    with path.open("x", encoding="utf-8") as stream:
        json.dump(safe(value), stream, ensure_ascii=False, indent=2, allow_nan=False)


def audit_clean_manifest(path, root, *, workers=4, progress=lambda message: None):
    """Yazılmış manifesti yeniden okur; görüntü/hash, bbox ve split izolasyonunu doğrular."""
    root = Path(root).resolve()
    rows = []
    identities = set()
    paths = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row.get("label") not in EMOTION_CLASSES or row.get("split") not in SPLITS:
            raise DatasetFormatError("Clean manifest sınıf/split sözleşmesi bozuk.")
        labels = row.get("raw_labels")
        if not isinstance(labels, list) or not all(isinstance(v, str) for v in labels) or hedef_siniflar(labels) != (row["label"],):
            raise DatasetFormatError("Clean manifest label ham etiketlerle uyuşmuyor.")
        identity = (row["split"], row["sample_id"])
        if identity in identities:
            raise DatasetFormatError("Clean manifest kişi kimliği tekrarlı.")
        identities.add(identity)
        image = resolve_image_path(root, row["image_path"])
        relative = image.relative_to(root).parts
        if len(relative) < 3 or relative[0] != "emotic" or row.get("source") != relative[1]:
            raise DatasetFormatError("Clean manifest source gerçek görüntü yoluyla uyuşmuyor.")
        paths[image] = None
        rows.append(row)
    if not rows:
        raise DatasetFormatError("Clean manifest boş.")
    inventory = _image_inventory(sorted(paths), workers, progress, pixels=True)
    seen_hashes = {}
    clipped = 0
    for row in rows:
        image = resolve_image_path(root, row["image_path"])
        info = inventory[image]
        if row["image_hash"] != info["image_hash"]:
            raise DatasetFormatError("Clean manifest image_hash gerçek dosyayla uyuşmuyor.")
        if row["image_hash"] in seen_hashes and seen_hashes[row["image_hash"]] != row["split"]:
            raise DatasetFormatError("Clean manifest cross-split leakage içeriyor.")
        seen_hashes[row["image_hash"]] = row["split"]
        quality = classify_bbox(row["bbox"], info["size"])
        original = classify_bbox(row["original_bbox"], info["size"])
        if quality.reasons or quality.cleaned is None or original.cleaned != tuple(row["bbox"]) or row["cleaned_bbox"] != row["bbox"]:
            raise DatasetFormatError("Clean manifest bbox/recovery metadata uyuşmuyor.")
        if tuple(row["image_size"]) != info["size"]:
            raise DatasetFormatError("Clean manifest görüntü boyutu uyuşmuyor.")
        if not isinstance(row.get("source"), str) or not row["source"]:
            raise DatasetFormatError("Clean manifest source gerekli.")
        clipped += original.recoverable
    counts = class_statistics(rows)
    return {"accepted_splits": {s: sum(counts[c][s] for c in counts) for s in SPLITS},
            "accepted_total": len(rows), "classes": counts, "unique_images": len(inventory),
            "missing_or_unreadable_images": 0, "cross_split_hash_groups": 0,
            "invalid_bbox": 0, "clipped_samples": clipped}


def build_clean_manifest(root, output_dir, *, workers=4, beta=0.999, progress=print):
    root, output_dir = Path(root).resolve(), Path(output_dir).resolve()
    if output_dir.is_relative_to(root):
        raise DatasetFormatError("Çıktı dataset kökünün içinde olamaz.")
    if not 1 <= workers <= 8 or not 0 < beta < 1:
        raise DatasetFormatError("workers 1–8, beta 0–1 aralığında olmalı.")
    if output_dir.exists():
        raise DatasetFormatError("Çıktı klasörü mevcut; üzerine yazılmaz. Yeni bir çıktı yolu seç.")
    annotation = root / "Annotations" / "Annotations.mat"
    for source in ("ade20k", "emodb_small", "framesdb", "mscoco"):
        if not (root / "emotic" / source).is_dir():
            raise DatasetNotReadyError(f"Eksik görüntü kaynağı: {source}")
    annotation_before = image_sha256(annotation)
    raw = load_emotic_mat(annotation)
    if {k for k in raw if not str(k).startswith("__")} != set(SPLITS):
        raise DatasetFormatError("Gerçek EMOTIC train/val/test kökü gerekli.")
    records = []
    for split in SPLITS:
        for image_index, record in enumerate(as_records(raw[split], split)):
            path = resolve_emotic_image_path(root, record.get("folder", ""), record["filename"])
            records.append((split, image_index, record, path))
    paths = sorted({record[3] for record in records})
    progress(f"{len(records)} image record; {len(paths)} benzersiz dosyada SHA-256/header kontrolü.")
    inventory = _image_inventory(paths, workers, progress)
    rows, bbox_details, size_mismatch_details = [], [], []
    primary, flags = Counter(), Counter()
    actual_primary, actual_flags = Counter(), Counter()
    recoverable = unrecoverable = valid = size_mismatch = 0
    for split, image_index, record, path in records:
        info = inventory[path]
        annotation_size = parse_image_size(record["image_size"])
        size_mismatch += annotation_size != info["size"]
        if annotation_size != info["size"]:
            size_mismatch_details.append({"image_path": path.relative_to(root).as_posix(), "split": split,
                "annotation_size": annotation_size, "actual_size": info["size"]})
        for person_index, person in enumerate(as_records(record["person"], "person")):
            extracted = extract_train_person(person) if split == "train" else extract_eval_person(person)
            quality = classify_bbox(extracted["bbox"], info["size"])
            old_quality = classify_bbox(extracted["bbox"], annotation_size)
            targets = hedef_siniflar(extracted["categories"])
            relative = path.relative_to(root).as_posix()
            row = {"sample_id": f"{split}:{image_index}:{person_index}", "image_record_index": image_index,
                   "person_index": person_index, "image_path": relative, "source": path.relative_to(root / "emotic").parts[0],
                   "image_hash": info["image_hash"], "split": split, "original_bbox": quality.original,
                   "cleaned_bbox": quality.cleaned, "targets": targets, "raw_labels": extracted["categories"],
                   "image_size": info["size"], "annotation_image_size": annotation_size,
                   "category_source": extracted["category_source"], "bbox_reasons": quality.reasons}
            rows.append(row)
            if old_quality.reasons:
                primary[old_quality.reasons[0]] += 1
                flags.update(old_quality.reasons)
            if quality.reasons:
                actual_primary[quality.reasons[0]] += 1
                actual_flags.update(quality.reasons)
                recoverable += quality.recoverable
                unrecoverable += quality.cleaned is None
            else:
                valid += 1
            if old_quality.reasons or quality.reasons:
                bbox_details.append(row | {"annotation_bbox_reasons": old_quality.reasons})
    progress("Kişi metadata tamamlandı; hash grupları ve clean manifest hazırlanıyor.")
    leakage, groups = duplicate_analysis(rows)
    # A19 yalnız bbox'ı sıkı kurallarla geçerli kişilerden görüntüleri taramıştı.
    a19_rows = [r for r in rows if not classify_bbox(r["original_bbox"], r["annotation_image_size"]).reasons]
    a19_leakage, _ = duplicate_analysis(a19_rows)
    cleaned, excluded = clean_rows(rows)
    before_dedup = Counter(r["split"] for r in rows if r["cleaned_bbox"] is not None and len(r["targets"]) == 1)
    output_dir.mkdir(parents=True, exist_ok=False)
    manifest = output_dir / "emotic_clean_manifest.jsonl"
    with manifest.open("x", encoding="utf-8") as stream:
        for row in cleaned:
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
    _write_json(output_dir / "duplicate_groups.json", groups)
    _write_json(output_dir / "bbox_issues.json", bbox_details)
    progress("Yazılmış manifest yeniden açılarak gerçek görüntüler/hash/bbox/split denetleniyor.")
    audit = audit_clean_manifest(manifest, root, workers=workers, progress=progress)
    train = {c: audit["classes"][c]["train"] for c in EMOTION_CLASSES}
    test = {c: audit["classes"][c]["test"] for c in EMOTION_CLASSES}
    weights = weighting_candidates(train, beta=beta)
    annotation_after = image_sha256(annotation)
    if annotation_before != annotation_after:
        raise DatasetFormatError("Annotation çalışma sırasında değişti; sonuç güvenilir değil.")
    summary = {"dataset_root": str(root), "manifest": str(manifest), "policy": "test > val > train; no split moves",
        "image_records": len(records), "persons": len(rows), "unique_source_images": len(inventory),
        "a19_compatible_duplicates": a19_leakage, "all_annotation_duplicates": leakage,
        "bbox": {"annotation_invalid": sum(primary.values()), "annotation_primary_reasons": {r: primary[r] for r in BBOX_REASONS},
            "annotation_reason_flags": {r: flags[r] for r in BBOX_REASONS}, "actual_invalid": sum(actual_primary.values()),
            "actual_primary_reasons": {r: actual_primary[r] for r in BBOX_REASONS},
            "actual_reason_flags": {r: actual_flags[r] for r in BBOX_REASONS},
            "valid": valid, "recoverable": recoverable, "unrecoverable": unrecoverable,
            "clipped_in_final_manifest": audit["clipped_samples"], "image_size_mismatches": size_mismatch,
            "image_size_mismatch_details": size_mismatch_details},
        "eligible_after_bbox_before_dedup": dict(before_dedup), "excluded_by_priority_then_bbox_then_label": excluded,
        "clean_audit": audit, "train_counts": train,
        "train_percentages": {c: 100 * n / sum(train.values()) for c, n in train.items()},
        "train_max_min_ratio": max(train.values()) / min(train.values()),
        "weight_normalization": "arithmetic mean across 7 classes = 1", "effective_number_beta": beta,
        "weights": weights, "majority_baseline": majority_baseline(train, test),
        "annotation_sha256_before": annotation_before, "annotation_sha256_after": annotation_after,
        "manifest_sha256": image_sha256(manifest), "training_started": False}
    _write_json(output_dir / "summary.json", summary)
    progress(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description="A20 derived EMOTIC manifest; eğitim yapmaz.")
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--beta", type=float, default=0.999)
    args = parser.parse_args(argv)
    try:
        build_clean_manifest(args.root, args.output_dir, workers=args.workers, beta=args.beta)
    except (DatasetFormatError, DatasetNotReadyError, OSError, ValueError) as hata:
        print(f"A20 başarısız: {hata}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
