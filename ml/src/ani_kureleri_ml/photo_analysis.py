"""A30.3 full-photo person boxes and A22 inference, without persistent image writes."""
import argparse
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
from threading import Lock
import time

import numpy as np
from PIL import Image, ImageOps

from .inference import MAX_BYTES, PersonInference, decode_crop

DETECTOR_VERSION = "opencv-zoo-nanodet-2022nov"
DETECTOR_SHA256 = "4b82da9944b88577175ee23a459dce2e26e6e4be573def65b1055dc2d9720186"
INPUT_SIZE = 416
STRIDES = (8, 16, 32)
MIN_CONFIDENCE = 0.45
NMS_IOU = 0.60
MAX_PEOPLE = 32


@dataclass(frozen=True)
class PersonBox:
    xyxy: tuple[float, float, float, float]
    score: float


def validated_boxes(detections, width, height):
    boxes = []
    for detection in detections:
        x1, y1, x2, y2 = detection.xyxy
        score = detection.score
        if not all(math.isfinite(value) for value in (x1, y1, x2, y2, score)):
            continue
        if not MIN_CONFIDENCE <= score <= 1 or x2 <= x1 or y2 <= y1:
            continue
        bounded = (max(0, math.floor(x1)), max(0, math.floor(y1)),
                   min(width, math.ceil(x2)), min(height, math.ceil(y2)))
        if min(bounded[2] - bounded[0], bounded[3] - bounded[1]) < 8:
            continue
        boxes.append(PersonBox(bounded, score))

    # Person-only suppression, in original coordinates after clipping.
    ordered = sorted(boxes, key=lambda box: (-box.score, box.xyxy))
    selected = []
    while ordered:
        current, *ordered = ordered
        selected.append(current)
        if len(selected) > MAX_PEOPLE:
            raise ValueError(f"At most {MAX_PEOPLE} detected people can be analyzed per request.")
        ordered = [other for other in ordered if box_iou(current.xyxy, other.xyxy) <= NMS_IOU]
    return sorted(selected, key=lambda box: (box.xyxy[0], box.xyxy[1], -box.score))


def box_iou(first, second):
    ax, ay, bx, by = first
    cx, cy, dx, dy = second
    overlap = max(0, min(bx, dx) - max(ax, cx)) * max(0, min(by, dy) - max(ay, cy))
    return overlap / ((bx - ax) * (by - ay) + (dx - cx) * (dy - cy) - overlap)


def detector_input(image):
    ratio = INPUT_SIZE / max(image.size)
    width, height = [max(1, round(side * ratio)) for side in image.size]
    left, top = (INPUT_SIZE - width) // 2, (INPUT_SIZE - height) // 2
    canvas = Image.new("RGB", (INPUT_SIZE, INPUT_SIZE))
    canvas.paste(image.resize((width, height), Image.Resampling.BILINEAR), (left, top))
    bgr = np.asarray(canvas, dtype=np.float32)[..., ::-1]
    mean = np.array([103.53, 116.28, 123.675], dtype=np.float32)
    std = np.array([57.375, 57.12, 58.395], dtype=np.float32)
    blob = np.ascontiguousarray(((bgr - mean) / std).transpose(2, 0, 1)[None])
    return blob, (left, top, width / image.width, height / image.height)


def decode_nanodet(outputs, geometry):
    """Decode COCO person class only from NanoDet distributional regression."""
    level_pairs = {}
    for output in outputs:
        if output.ndim != 3 or output.shape[0] != 1 or output.shape[2] not in (80, 32):
            raise RuntimeError("Unexpected NanoDet output")
        key = (output.shape[1], output.shape[2])
        if key in level_pairs:
            raise RuntimeError("Duplicate NanoDet output")
        level_pairs[key] = output[0]
    if len(level_pairs) != 2 * len(STRIDES):
        raise RuntimeError("Expected three NanoDet feature levels")
    left, top, sx, sy = geometry
    result = []
    for stride in STRIDES:
        size = INPUT_SIZE // stride
        scores = level_pairs.get((size * size, 80))
        boxes = level_pairs.get((size * size, 32))
        if scores is None or boxes is None:
            raise RuntimeError("Missing NanoDet feature level")
        if not np.isfinite(scores).all() or not np.isfinite(boxes).all():
            raise RuntimeError("Nonfinite NanoDet output")
        keep = np.flatnonzero((scores[:, 0] >= MIN_CONFIDENCE) & (scores.argmax(axis=1) == 0))
        # COCO class index 0 is person for this exact model.
        logits = boxes[keep].reshape(-1, 4, 8)
        exponents = np.exp(logits - logits.max(axis=2, keepdims=True))
        distances = (exponents @ np.arange(8)) / exponents.sum(axis=2) * stride
        for index, (l, t, r, b) in zip(keep, distances):
            x = (index % size) * stride + (stride - 1) / 2
            y = (index // size) * stride + (stride - 1) / 2
            box = ((x - l - left) / sx, (y - t - top) / sy,
                   (x + r - left) / sx, (y + b - top) / sy)
            result.append(PersonBox(tuple(map(float, box)), float(scores[index, 0])))
    return result


class NanoDetPeople:
    def __init__(self, checkpoint):
        payload = Path(checkpoint).read_bytes()
        if hashlib.sha256(payload).hexdigest() != DETECTOR_SHA256:
            raise ValueError("NanoDet weight digest mismatch")
        import onnxruntime as ort

        options = ort.SessionOptions()
        # The pinned ONNX export lists constant initializers as graph inputs.
        options.log_severity_level = 3
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(payload, options, providers=["CPUExecutionProvider"])
        network_input, = self.session.get_inputs()
        if network_input.shape != [1, 3, INPUT_SIZE, INPUT_SIZE] or network_input.type != "tensor(float)":
            raise ValueError("NanoDet input contract mismatch")
        self.input_name = network_input.name

    def detect(self, image):
        blob, geometry = detector_input(image)
        return decode_nanodet(self.session.run(None, {self.input_name: blob}), geometry)


class PhotoAnalysis:
    def __init__(self, detector, person_inference):
        self.detector = detector
        self.person_inference = person_inference
        self.lock = Lock()

    def analyze(self, content):
        with self.lock:
            try:
                image = ImageOps.exif_transpose(decode_crop(content))
            except (OSError, SyntaxError) as exc:
                raise ValueError("Unreadable photo orientation") from exc
            return self._analyze(image)

    def _analyze(self, image):
        started = time.perf_counter()
        boxes = validated_boxes(self.detector.detect(image), *image.size)
        detection_seconds = time.perf_counter() - started
        people = []
        inference_seconds = 0.0
        for index, box in enumerate(boxes, 1):
            crop = image.crop(box.xyxy)
            started = time.perf_counter()
            prediction = self.person_inference.predict_rgb_crop(crop)
            spent = time.perf_counter() - started
            inference_seconds += spent
            people.append({"person_id": index, "bbox": list(box.xyxy), "detection_confidence": box.score,
                           "prediction": prediction, "inference_ms": round(spent * 1000, 3)})
        status = "no_person" if not people else "single_person" if len(people) == 1 else "multiple_people"
        return {"status": status, "image_width": image.width, "image_height": image.height,
                "scene_analysis": "pending" if not people else "not_requested",
                "detector_version": DETECTOR_VERSION, "people": people,
                "detection_ms": round(detection_seconds * 1000, 3),
                "inference_ms": round(inference_seconds * 1000, 3)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("photos", type=Path, nargs="+")
    parser.add_argument("--detector", type=Path, default=Path("ml/artifacts/A30.3/nanodet.onnx"))
    parser.add_argument("--checkpoint", type=Path, default=Path("ml/artifacts/A22/best_model.pt"))
    args = parser.parse_args()
    import torch

    torch.set_num_threads(4)
    analyzer = PhotoAnalysis(NanoDetPeople(args.detector), PersonInference(args.checkpoint))
    failed = False
    for path in args.photos:
        try:
            with path.open("rb") as file:
                result = analyzer.analyze(file.read(MAX_BYTES + 1))
            print(json.dumps({"file": str(path), **result}))
        except (OSError, ValueError, RuntimeError) as exc:
            print(json.dumps({"file": str(path), "error": str(exc)}))
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
