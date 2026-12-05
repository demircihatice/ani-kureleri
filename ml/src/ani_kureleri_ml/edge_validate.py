"""Compare A32.1 ONNX models with the local A31.5 path on the same inputs."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
from PIL import ImageOps
import torch

from .compare_transfer_photos import YuNetAlignment, observe_people
from .edge_measure import cpu_session
from .edge_onnx import MODEL_FILES
from .emotions import EMOTION_CLASSES
from .face_prepare import SETTINGS, sha
from .inference import decode_crop
from .photo_analysis import NanoDetPeople
from .scene_emotions import SCENE_CLASSES
from .train import write_json
from .unified_photo import LocalModels, analyze_photo

# Declared before model comparison. End-to-end allows image rasterization differences.
MAX_SCORE = 1e-5
MEAN_SCORE = 1e-6
MAX_PIPELINE_SCORE = 2e-3
MAX_FACE_PX = .25
MAX_FACE_SCORE = 1e-5


class YuNetCPU:
    """Adapt raw YuNet ORT tensors to the established OpenCV FaceDetectorYN interface."""
    def __init__(self, path, cv):
        self.session = cpu_session(path)
        self.cv = cv
        self.input_name = self.session.get_inputs()[0].name
        self.output_names = [out.name for out in self.session.get_outputs()]
        self.size = None

    def setInputSize(self, size):
        self.size = size

    def detect(self, bgr):
        height, width = bgr.shape[:2]
        if self.size != (width, height) or width % 32 or height % 32:
            raise ValueError("Unexpected YuNet padded image dimensions")
        blob = np.ascontiguousarray(bgr.transpose(2, 0, 1)[None], dtype=np.float32)
        outputs = dict(zip(self.output_names, self.session.run(None, {self.input_name: blob}), strict=True))
        rows = []
        for stride in (8, 16, 32):
            scores = np.sqrt(np.clip(outputs[f"cls_{stride}"][0, :, 0], 0, 1)
                             * np.clip(outputs[f"obj_{stride}"][0, :, 0], 0, 1))
            idx = np.flatnonzero(scores >= SETTINGS["confidence"])
            cells = np.stack((idx % (width // stride), idx // (width // stride)), 1).astype(np.float32)
            boxes = outputs[f"bbox_{stride}"][0, idx]
            wh = np.exp(boxes[:, 2:]) * stride
            xy = (cells + boxes[:, :2]) * stride - wh / 2
            landmarks = (outputs[f"kps_{stride}"][0, idx].reshape(-1, 5, 2) + cells[:, None]) * stride
            rows.append(np.column_stack((xy, wh, landmarks.reshape(-1, 10), scores[idx])))
        faces = np.concatenate(rows)
        if len(faces) > 1:
            selected = self.cv.dnn.NMSBoxes(faces[:, :4].astype(int).tolist(), faces[:, 14].tolist(),
                                            SETTINGS["confidence"], SETTINGS["nms"], top_k=5000)
            faces = faces[np.asarray(selected, dtype=int).reshape(-1)]
        return 1, faces if len(faces) else None


def softmax(logits):
    values = np.exp(logits - np.max(logits))
    return values / values.sum()


def prediction(logits, classes, version):
    scores = softmax(logits.ravel())
    index = int(scores.argmax())
    return {"emotion": classes[index], "confidence": float(scores[index]),
            "probabilities": dict(zip(classes, map(float, scores), strict=True)), "model_version": version}


def run_tensor(session, value):
    return session.run(None, {session.get_inputs()[0].name: value})[0]


def differences(expected, actual):
    expected, actual = np.asarray(expected), np.asarray(actual)
    if expected.shape != actual.shape or not np.isfinite(expected).all() or not np.isfinite(actual).all():
        raise ValueError("Scores are nonfinite or shapes differ")
    first, second = (np.argsort(-v, kind="stable") for v in (expected, actual))
    delta = np.abs(expected - actual)
    return {"max_abs": float(delta.max()), "mean_abs": float(delta.mean()),
            "top1_match": bool(first[0] == second[0]), "ordered_top2_match": bool(np.array_equal(first[:2], second[:2]))}


def compare_scores(first, second, key="probabilities"):
    expected, actual = first[key], second[key]
    if expected.keys() != actual.keys():
        raise ValueError("Score classes differ")
    return differences(list(expected.values()), [actual[label] for label in expected])


def compare_routing(reference, candidate):
    route_ok = all(reference[key] == candidate[key] for key in (
        "person_detection", "person_count", "face_count", "aligned_face_count", "person_duplicates_removed",
        "target_selection_required", "default_target_id"))
    if len(reference["targets"]) != len(candidate["targets"]):
        return {"routes_match": False, "policy_match": False, "target_comparisons": []}
    policy_ok = True
    rows = []
    for first, second in zip(reference["targets"], candidate["targets"], strict=True):
        route_ok &= all(first.get(key) == second.get(key) for key in ("target_id", "bbox", "face_status"))
        a, b = first["prediction"], second["prediction"]
        route_ok &= all(a[key] == b[key] for key in ("analysis_type", "model_version", "fallback_used"))
        policy_ok &= a["decision"]["reasons"] == b["decision"]["reasons"]
        policy_ok &= a["decision"]["near_top"] == b["decision"]["near_top"]
        policy_ok &= [s["app_emotion"] for s in a["decision"]["suggestions"]] == [
            s["app_emotion"] for s in b["decision"]["suggestions"]]
        if a["original_scores"].keys() == b["original_scores"].keys():
            rows.append({"target": first["target_id"], "model_version": a["model_version"],
                         **compare_scores(a, b, "original_scores")})
    return {"routes_match": route_ok, "policy_match": policy_ok, "target_comparisons": rows}


@torch.inference_mode()
def parity(root, output, paths):
    models = LocalModels(root, root / "A30.4/permission_record.txt")
    names = ("a22", "scene", "face_encoder", "face_head")
    sessions = {key: cpu_session(output / MODEL_FILES[key]) for key in names}
    detector = NanoDetPeople(output / MODEL_FILES["nanodet"])
    reference_aligner = models.aligner
    face_aligner = YuNetAlignment(root / "A30/detector/yunet.onnx")
    face_aligner.detector = YuNetCPU(output / MODEL_FILES["yunet_dynamic"], face_aligner.cv)

    def a22(crop):
        tensor, _ = models.person_model.transform(crop, crop)
        return prediction(run_tensor(sessions["a22"], tensor[None].numpy()), EMOTION_CLASSES, "A22")

    def scene(image):
        tensor = models.scene_model.encoder.transform(image)
        return prediction(run_tensor(sessions["scene"], tensor[None].numpy()), SCENE_CLASSES, "A31.3")

    def face(image):
        encoder = models.face_model.encoder
        pixels = np.asarray(image, dtype=np.float32) / 255
        tensor = np.ascontiguousarray(((pixels - encoder.mean) / encoder.std).transpose(2, 0, 1)[None])
        features = run_tensor(sessions["face_encoder"], tensor)
        return prediction(run_tensor(sessions["face_head"], features), EMOTION_CLASSES, "A30.4")

    rows, routes, face_geometry = [], [], []
    for path in paths:
        content = path.read_bytes()
        image = ImageOps.exif_transpose(decode_crop(content))
        rows.append({"model": "A31.3", "photo": path.name,
                     **compare_scores(models.scene_model.predict(image), scene(image))})
        boxes, kept, _, ownership, _, _, _ = observe_people(image, models.detector, reference_aligner)
        for index in kept:
            box = boxes[index]
            crop = image.crop(box.xyxy)
            rows.append({"model": "A22", "photo": path.name,
                         **compare_scores(models.person_model.predict_rgb_crop(crop), a22(crop))})
            observations = [aligner.observe(crop, box.xyxy) for aligner in (reference_aligner, face_aligner)]
            geometry = {"photo": path.name, "counts": list(map(len, observations)), "max_pixels": 0., "max_score": 0.}
            for ref, ort in zip(*observations):
                delta = np.abs(np.r_[ref.bbox, np.ravel(ref.landmarks)] - np.r_[ort.bbox, np.ravel(ort.landmarks)])
                geometry["max_pixels"] = max(geometry["max_pixels"], float(delta.max()))
                geometry["max_score"] = max(geometry["max_score"], abs(ref.score - ort.score))
            face_geometry.append(geometry)
            _, owner = ownership[index]
            aligned = reference_aligner.align_face(crop, box.xyxy, owner) if owner else None
            if aligned is not None:
                rows.append({"model": "A30.4", "photo": path.name,
                             **compare_scores(models.face_model.predict(aligned), face(aligned))})
        from .emotion_decision import DecisionConfig
        reference = models.analyze(content, DecisionConfig())
        candidate = analyze_photo(content, detector, face_aligner, a22, face, scene)
        routes.append({"photo": path.name, "people": reference["person_count"],
                       "faces": reference["face_count"], **compare_routing(reference, candidate)})
    return rows, routes, face_geometry


def run(root, paths):
    output = root / "A32.1"
    manifest = json.loads((output / "model_manifest.json").read_text(encoding="utf-8"))
    measures = {}
    for key, info in manifest["models"].items():
        path = output / info["file"]
        if sha(path) != info["sha256"]:
            raise ValueError(f"ONNX artifact digest differs: {key}")
        worker = subprocess.run([sys.executable, "-m", "ani_kureleri_ml.edge_measure", str(path)],
                                capture_output=True, text=True, check=True)
        measures[key] = json.loads(worker.stdout)
        checker = subprocess.run([sys.executable, "-m", "onnxruntime.tools.check_onnx_model_mobile_usability",
                                  str(path)], capture_output=True, text=True)
        (output / f"{key}_usability.txt").write_text(checker.stdout + checker.stderr, encoding="utf-8")
        measures[key]["usability_checker_exit_code"] = checker.returncode
        print(f"Measured {key}", flush=True)
    write_json(output / "desktop_resources.json", measures)
    rows, routes, geometry = parity(root, output, paths)
    passed = (all(row["max_abs"] <= MAX_SCORE and row["mean_abs"] <= MEAN_SCORE
                  and row["top1_match"] and row["ordered_top2_match"] for row in rows)
              and {row["model"] for row in rows} == {"A22", "A30.4", "A31.3"}
              and all(r["routes_match"] and r["policy_match"]
                      and all(t["max_abs"] <= MAX_PIPELINE_SCORE and t["top1_match"] and t["ordered_top2_match"]
                              for t in r["target_comparisons"]) for r in routes)
              and all(len(set(g["counts"])) == 1 and g["max_pixels"] <= MAX_FACE_PX
                      and g["max_score"] <= MAX_FACE_SCORE for g in geometry))
    write_json(output / "numerical_parity.json", {
        "passed": passed, "limits": {"max_score": MAX_SCORE, "mean_score": MEAN_SCORE,
                                     "pipeline_max_score": MAX_PIPELINE_SCORE,
                                     "face_geometry_pixels": MAX_FACE_PX, "face_score": MAX_FACE_SCORE},
        "classifiers": rows, "routing": routes, "face_geometry": geometry,
    })
    return 0 if passed else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=Path("ml/artifacts"))
    parser.add_argument("photos", type=Path, nargs="+")
    args = parser.parse_args()
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    raise SystemExit(run(args.artifacts, args.photos))
