"""Recover candidate train annotations and audit YuNet coverage without writing images."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from io import BytesIO
import json
import math
from pathlib import Path
import sqlite3

import numpy as np
from PIL import Image
from scipy.io import loadmat

from .data_quality import classify_bbox
from .emotic import extract_train_person
from .emotic_schema import as_records, resolve_emotic_image_path
from .emotions import EMOTION_CLASSES, hedef_siniflar
from .face_prepare import SETTINGS, YUNET_SHA, align, candidates, image_bytes, select_face, sha
from .face_control import digest
from .train import write_json
from .transfer_stability import read_json


def inventory(artifacts):
    a20 = artifacts / "A20"
    summary = read_json(a20 / "summary.json")
    manifest = a20 / "emotic_clean_manifest.jsonl"
    if sha(manifest) != summary["manifest_sha256"]:
        raise ValueError("A20 clean manifest checksum differs")
    groups = read_json(a20 / "duplicate_groups.json")
    if len(groups) != summary["all_annotation_duplicates"]["cross_split_groups"]:
        raise ValueError("A20 cross-split group count differs")
    blocked_hashes = {group["image_hash"] for group in groups}
    blocked_paths = {row["image_path"] for group in groups for row in group["people"]}
    clean = defaultdict(list)
    with manifest.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            if row["split"] == "train":
                clean[row["image_hash"]].append(row)
            else:
                # Reuse A20 identities as a denylist. Never load held-out labels or images.
                blocked_hashes.add(row["image_hash"])
                blocked_paths.add(row["image_path"])
    prepared = artifacts / "A30/prepared/faces.sqlite"
    with closing(sqlite3.connect(prepared.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        old_crops = {row[0] for row in db.execute(
            "SELECT crop_sha FROM faces WHERE split IN ('train','val') AND status='accepted'")}
    return summary, blocked_hashes, blocked_paths, clean, old_crops


def bounds(bbox, size):
    quality = classify_bbox(bbox, size)
    if quality.cleaned is None:
        return None
    a, b, c, d = quality.cleaned
    box = (math.ceil(a), math.ceil(b), math.floor(c), math.floor(d))
    return box if box[2] > box[0] and box[3] > box[1] else None


def aligned_face(image, box, neighbors, detector, cv):
    pixels = np.asarray(image.crop(box))
    faces = candidates(pixels, detector, cv)
    offset = np.array(box[:2])
    faces[:, :2] += offset
    faces[:, 4:14] += np.tile(offset, 5)
    status, face = select_face(faces, box, neighbors)
    if face is None:
        return status, None
    aligned = align(pixels, face[4:14].reshape(5, 2) - offset, cv)
    return ("accepted", aligned) if aligned else ("alignment_failed", None)


def write_face_manifest(artifacts, clean, additions, output):
    """Join existing cache references and new crop checksums, retaining every positive label."""
    by_id = {row["sample_id"]: row for rows in clean.values() for row in rows}
    prepared = artifacts / "A30/prepared/faces.sqlite"
    with closing(sqlite3.connect(prepared.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        old_faces = db.execute(
            "SELECT sample_id,label,crop_sha FROM faces WHERE split='train' AND status='accepted' ORDER BY sample_id"
        ).fetchall()
    if len(old_faces) != 3676 or any(by_id[i]["label"] != label for i, label, _ in old_faces):
        raise ValueError("The clean training face inventory differs")
    existing = [{"sample_id": i, "split": "train", "image_path": by_id[i]["image_path"],
                 "image_hash": by_id[i]["image_hash"], "bbox": by_id[i]["bbox"], "targets": [label],
                 "crop_sha": checksum, "feature_source": "existing_cache"} for i, label, checksum in old_faces]
    new_faces = [{**row, "feature_source": "pending_extraction"} for row in additions if row["face_status"] == "accepted"]
    rows = existing + new_faces
    if len({row["sample_id"] for row in rows}) != len(rows):
        raise ValueError("Repeated face ID in candidate training manifest")
    write_json(output / "multilabel_face_train.json", rows)


def run(artifacts):
    import cv2 as cv

    summary, blocked_hashes, blocked_paths, clean, seen_crops = inventory(artifacts)
    root = Path(summary["dataset_root"]).resolve()
    annotations = root / "Annotations/Annotations.mat"
    model = artifacts / "A30/detector/yunet.onnx"
    if sha(annotations) != summary["annotation_sha256_before"] or sha(model) != YUNET_SHA:
        raise ValueError("Original annotation or detector checksum differs")
    cv.setNumThreads(2)
    detector = cv.FaceDetectorYN.create(str(model), "", (320, 320),
                                       SETTINGS["confidence"], SETTINGS["nms"], 5000,
                                       cv.dnn.DNN_BACKEND_OPENCV, cv.dnn.DNN_TARGET_CPU)
    raw = loadmat(annotations, variable_names=("train",), simplify_cells=True, appendmat=False)
    counts, combinations, face_counts = Counter(), Counter(), Counter()
    totals = {name: Counter() for name in ("original", "person", "face")}
    canon = {key: min(row["image_record_index"] for row in rows) for key, rows in clean.items()}
    rows = []
    for image_id, record in enumerate(as_records(raw["train"], "train")):
        people = [extract_train_person(p) for p in as_records(record["person"], "person")]
        labels = [hedef_siniflar(p["categories"]) for p in people]
        eligible = [i for i, tags in enumerate(labels) if len(tags) > 1]
        if not eligible:
            continue
        counts["original"] += len(eligible)
        totals["original"].update(tag for i in eligible for tag in labels[i])

        path = resolve_emotic_image_path(root, record.get("folder", ""), record["filename"])
        relative = path.relative_to(root).as_posix()
        if relative in blocked_paths:
            counts["held_out_identity"] += len(eligible)
            continue
        data = path.read_bytes()
        image_sha = digest(data)
        if image_sha in blocked_hashes:
            counts["held_out_identity"] += len(eligible)
            continue
        if canon.setdefault(image_sha, image_id) != image_id:
            counts["duplicate_image_record"] += len(eligible)
            continue
        with Image.open(BytesIO(data)) as source:
            image = source.convert("RGB")
        boxes = [bounds(p["bbox"], image.size) for p in people]
        seen_boxes = {bounds(row["bbox"], image.size) for row in clean.get(image_sha, ())}
        for i in eligible:
            box = boxes[i]
            if box is None or box in seen_boxes:
                counts["invalid_bbox" if box is None else "duplicate_person"] += 1
                continue
            seen_boxes.add(box)
            neighbors = sorted({other for other in boxes if other is not None and other != box})
            status, aligned = aligned_face(image, box, neighbors, detector, cv)
            crop_sha = digest(image_bytes(aligned)) if aligned is not None else None
            if crop_sha is not None:
                if crop_sha in seen_crops:
                    status = "duplicate_aligned_face"
                else:
                    seen_crops.add(crop_sha)
            counts["person"] += 1
            totals["person"].update(labels[i])
            combinations["+".join(labels[i])] += 1
            face_counts[status] += 1
            if status == "accepted":
                totals["face"].update(labels[i])
            rows.append({"sample_id": f"train:{image_id}:{i}", "split": "train", "image_path": relative,
                         "image_hash": image_sha, "bbox": box, "targets": labels[i],
                         "raw_labels": people[i]["categories"], "face_status": status, "crop_sha": crop_sha})
            if counts["person"] % 250 == 0:
                print(f"{counts['person']} candidate people audited", flush=True)

    if (counts["original"] != counts["person"] + sum(counts[key] for key in (
            "held_out_identity", "duplicate_image_record", "invalid_bbox", "duplicate_person"))
            or sum(face_counts.values()) != counts["person"]):
        raise ValueError("Audit counts do not reconcile")
    output = artifacts / "emotieff_transfer" / "minority_balance"
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "multilabel_train_audit.json", {
        "counts": dict(counts), "tag_counts": {scope: {tag: c[tag] for tag in EMOTION_CLASSES}
                                               for scope, c in totals.items()},
        "unique_candidate_images": len({row["image_hash"] for row in rows}),
        "face_status": dict(face_counts), "combinations": dict(combinations.most_common()),
        "val_or_test_images_opened": 0, "opencv": cv.__version__, "annotation_sha256": sha(annotations),
        "a20_manifest_sha256": summary["manifest_sha256"],
    })
    write_json(output / "multilabel_train_candidates.json", rows)
    write_face_manifest(artifacts, clean, rows, output)
    print(dict(counts), dict(face_counts), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=Path("ml/artifacts"))
    run(parser.parse_args().artifacts)
