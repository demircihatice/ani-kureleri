"""Compare local A22 and A30.4 predictions for automatically detected people."""
import argparse
import csv
import json
from pathlib import Path
import sys
from time import perf_counter

import numpy as np
from PIL import ImageOps
import torch

from .emotions import EMOTION_CLASSES
from .face_control import LibreFaceEncoder
from .face_prepare import SETTINGS, YUNET_SHA, align, candidates, sha
from .inference import MAX_BYTES, PersonInference, decode_crop
from .photo_analysis import NanoDetPeople, validated_boxes
from .photo_people import PhotoFace, associate_faces, center_inside
from .train import load_checkpoint


class TransferInference:
    def __init__(self, package, permission, experiment):
        result = json.loads((experiment / "result.json").read_text(encoding="utf-8"))
        checkpoint = experiment / "best_model.pt"
        if sha(checkpoint) != result["best_checkpoint_sha256"]:
            raise ValueError("A30.4 checkpoint digest differs")
        self.encoder = LibreFaceEncoder(package, permission)
        self.head = torch.nn.Linear(512, len(EMOTION_CLASSES)).eval().requires_grad_(False)
        saved = load_checkpoint(checkpoint, self.head, "cpu")
        if (saved["config"] != result["protocol"]
                or any(saved["config"]["features"].get(key) != value
                       for key, value in self.encoder.config.items())):
            raise ValueError("A30.4 checkpoint and encoder provenance differ")

    @torch.inference_mode()
    def predict(self, image):
        features = torch.from_numpy(self.encoder.encode([image]))
        probabilities = self.head(features).softmax(1)[0]
        if not torch.isfinite(probabilities).all():
            raise ValueError("Invalid A30.4 probabilities")
        index = int(probabilities.argmax())
        return {"emotion": EMOTION_CLASSES[index], "confidence": float(probabilities[index]),
                "probabilities": dict(zip(EMOTION_CLASSES, probabilities.tolist())),
                "model_version": "A30.4"}


class YuNetAlignment:
    def __init__(self, path):
        if sha(path) != YUNET_SHA:
            raise ValueError("YuNet digest mismatch")
        import cv2

        self.cv = cv2
        cv2.setNumThreads(2)
        self.detector = cv2.FaceDetectorYN.create(
            str(path), "", (320, 320), SETTINGS["confidence"], SETTINGS["nms"], 5000,
            cv2.dnn.DNN_BACKEND_OPENCV, cv2.dnn.DNN_TARGET_CPU,
        )

    def observe(self, crop, target):
        pixels = np.asarray(crop)
        left, top, _, _ = target
        faces = candidates(pixels, self.detector, self.cv)
        detected = []
        for x, y, w, h, *details in faces:
            bounds = (x+left, y+top, x+w+left, y+h+top)
            if (np.isfinite((x, y, w, h, *details)).all() and min(w, h) >= SETTINGS["face_min_native"]
                    and center_inside(bounds, target)):
                points = np.asarray(details[:10]).reshape(5, 2) + (left, top)
                detected.append(PhotoFace(bounds, tuple(map(tuple, points)), details[-1]))
        return detected

    def align_face(self, crop, target, face):
        landmarks = np.asarray(face.landmarks) - target[:2]
        return align(np.asarray(crop), landmarks, self.cv)


def observe_people(image, people_detector, face_aligner):
    detect_started = perf_counter()
    boxes = validated_boxes(people_detector.detect(image), *image.size)
    detect_ms = (perf_counter() - detect_started) * 1000
    observations, observe_ms = [], []
    for box in boxes:
        started = perf_counter()
        observations.append(face_aligner.observe(image.crop(box.xyxy), box.xyxy))
        observe_ms.append((perf_counter() - started) * 1000)
    kept, duplicates, ownership, unique_faces = associate_faces(boxes, observations)
    return boxes, kept, duplicates, ownership, unique_faces, detect_ms, observe_ms


def compare_photo(content, people_detector, face_aligner, a22, transfer, expected=None):
    start = perf_counter()
    image = ImageOps.exif_transpose(decode_crop(content))
    boxes, kept, duplicates, ownership, unique_faces, detect_ms, observe_ms = observe_people(
        image, people_detector, face_aligner)
    people = []
    expected = expected or {}
    for index, box_index in enumerate(kept):
        box = boxes[box_index]
        crop = image.crop(box.xyxy)
        started = perf_counter()
        baseline = a22.predict_rgb_crop(crop)
        a22_ms = (perf_counter() - started) * 1000
        started = perf_counter()
        status, owned_face = ownership[box_index]
        face = face_aligner.align_face(crop, box.xyxy, owned_face) if owned_face is not None else None
        if owned_face is not None and face is None:
            status = "alignment_failed"
        face_ms = observe_ms[box_index] + (perf_counter() - started) * 1000
        started = perf_counter()
        candidate = transfer.predict(face) if face is not None else None
        transfer_ms = (perf_counter() - started) * 1000 if candidate is not None else None
        people.append({
            "person_id": index + 1, "bbox": list(box.xyxy), "detection_confidence": box.score,
            "face_status": status, "a22": baseline, "a30_4": candidate,
            "selected_prediction": candidate if candidate is not None else baseline,
            "fallback_used": candidate is None,
            "method": "a22_person_crop_fallback" if candidate is None else "a30_4_aligned_face",
            "label_changed": candidate["emotion"] != baseline["emotion"] if candidate else None,
            "a22_ms": round(a22_ms, 3), "face_ms": round(face_ms, 3),
            "a30_4_ms": round(transfer_ms, 3) if transfer_ms is not None else None,
        })
        if index + 1 in expected:
            label = expected[index + 1]
            people[-1]["expected"] = {"emotion": label, "a22_match": baseline["emotion"] == label,
                                      "a30_4_match": candidate["emotion"] == label if candidate else None,
                                      "selected_match": (candidate or baseline)["emotion"] == label}
    status = "no_person" if not people else "single_person" if len(people) == 1 else "multiple_people"
    return {"status": status, "people": people, "person_count": len(people), "face_count": len(unique_faces),
            "person_duplicates_removed": len(duplicates),
            "aligned_face_count": sum(p["face_status"] == "accepted" for p in people),
            "unmatched_expected": [{"person_id": i, "emotion": expected[i]}
                                   for i in sorted(expected) if i > len(people)],
            "detection_ms": round(detect_ms, 3),
            "total_ms": round((perf_counter() - start) * 1000, 3)}


def photo_key(value):
    return value.replace("\\", "/").removeprefix("./").casefold()


def expected_labels(path):
    if path is None:
        return {}
    entries = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != ["file", "person_id", "emotion"]:
            raise ValueError("Expected CSV header: file,person_id,emotion")
        for number, row in enumerate(reader, 2):
            try:
                filename = photo_key(row["file"].strip())
                person = int(row["person_id"])
                emotion = row["emotion"].strip().casefold()
            except (AttributeError, TypeError, ValueError) as exc:
                raise ValueError(f"Invalid expected-label row {number}") from exc
            people = entries.setdefault(filename, {})
            if (None in row or not filename or not 1 <= person <= 32
                    or emotion not in EMOTION_CLASSES or person in people):
                raise ValueError(f"Invalid or duplicate expected-label row {number}")
            people[person] = emotion
    return entries


def print_result(path, result):
    print(f"\n{path}")
    print(f"  Kisi: {result['person_count']} | Yuz: {result['face_count']} "
          f"({result['aligned_face_count']} hizalandi) | Islem: {result['total_ms']:.1f} ms")
    for person in result["people"]:
        change = person["label_changed"]
        difference = "karsilastirma yok" if change is None else ("farkli" if change else "ayni")
        print(f"  Kisi {person['person_id']} | {person['face_status']} | Yontem: {person['method']} "
              f"| Fallback: {'evet' if person['fallback_used'] else 'hayir'} | Tahmin: {difference}")
        for title, key in (("A22", "a22"), ("A30.4", "a30_4")):
            prediction = person[key]
            if prediction is None:
                print(f"     {title}: kullanilamadi")
                continue
            scores = "  ".join(f"{label}={prediction['probabilities'][label]:.4f}" for label in EMOTION_CLASSES)
            print(f"     {title}: {prediction['emotion']} ({prediction['confidence']:.4f}) | {scores}")
        if "expected" in person:
            check = person["expected"]
            matches = lambda value: "—" if value is None else ("evet" if value else "hayir")
            print(f"     Beklenen: {check['emotion']} | A22: {matches(check['a22_match'])} "
                  f"| A30.4: {matches(check['a30_4_match'])} | Secilen: {matches(check['selected_match'])}")
    for item in result["unmatched_expected"]:
        print(f"  Beklenen kisi {item['person_id']} ({item['emotion']}) tespit edilmedi.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("photos", nargs="*", type=Path)
    parser.add_argument("--folder", type=Path, help="Recursively scan supported image files once")
    parser.add_argument("--expected-labels", type=Path, help="Local UTF-8 CSV: file,person_id,emotion")
    parser.add_argument("--format", choices=("json", "text"), default="json")
    parser.add_argument("--artifacts", type=Path, default=Path("ml/artifacts"))
    parser.add_argument("--permission", type=Path, required=True)
    args = parser.parse_args()
    if bool(args.folder) == bool(args.photos):
        parser.error("Specify photo paths or --folder")
    paths = args.photos
    if args.folder:
        if not args.folder.is_dir():
            parser.error(f"Folder does not exist: {args.folder}")
        extensions = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
        paths = sorted(p for p in args.folder.rglob("*") if p.is_file() and p.suffix.lower() in extensions)
        if not paths:
            parser.error(f"No supported images found: {args.folder}")
    try:
        labels = expected_labels(args.expected_labels)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    keys = [photo_key(path.relative_to(args.folder).as_posix() if args.folder else path.name) for path in paths]
    if labels and len(set(keys)) != len(keys):
        parser.error("Expected labels need unique file names or relative folder paths")
    if missing := labels.keys() - set(keys):
        parser.error(f"Expected labels refer to files outside this run: {', '.join(sorted(missing))}")
    torch.set_num_threads(4)
    root = args.artifacts
    detector = NanoDetPeople(root / "A30.3/nanodet.onnx")
    aligner = YuNetAlignment(root / "A30/detector/yunet.onnx")
    a22 = PersonInference(root / "A22/best_model.pt")
    candidate = TransferInference(root / "A30/libreface.2.0.0.nupkg", args.permission, root / "A30.4")
    failed = False
    for path, key in zip(paths, keys, strict=True):
        try:
            with path.open("rb") as stream:
                result = compare_photo(stream.read(MAX_BYTES + 1), detector, aligner, a22, candidate, labels.get(key))
            if args.format == "text":
                print_result(path, result)
            else:
                print(json.dumps({"file": str(path), **result}))
        except (OSError, ValueError, RuntimeError) as exc:
            if args.format == "text":
                print(f"{path}: {exc}", file=sys.stderr)
            else:
                print(json.dumps({"file": str(path), "error": str(exc)}))
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
