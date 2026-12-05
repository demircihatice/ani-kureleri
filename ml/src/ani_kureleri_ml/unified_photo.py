"""A31.5 offline full-photo analysis and explicit user feedback."""
import argparse
from functools import cached_property
import json
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from PIL import ImageOps
import torch

from .compare_transfer_photos import TransferInference, YuNetAlignment, observe_people
from .emotion_decision import APP_COLORS, DecisionConfig, Thresholds, decide, feedback
from .inference import MAX_BYTES, PersonInference, decode_crop
from .photo_analysis import NanoDetPeople
from .scene_photo import SceneInference


def analyze_photo(content, detector, aligner, person_predict, face_predict, scene_predict,
                  config=DecisionConfig()):
    started = perf_counter()
    image = ImageOps.exif_transpose(decode_crop(content))
    boxes, kept, duplicates, ownership, faces, detect_ms, _ = observe_people(image, detector, aligner)
    targets = []
    for number, index in enumerate(kept, 1):
        box = boxes[index]
        crop = image.crop(box.xyxy)
        status, owned_face = ownership[index]
        aligned = aligner.align_face(crop, box.xyxy, owned_face) if owned_face is not None else None
        if owned_face is not None and aligned is None:
            status = "alignment_failed"
        fallback = aligned is None
        original = person_predict(crop) if fallback else face_predict(aligned)
        targets.append({"target_id": f"person:{number}", "person_id": number, "bbox": list(box.xyxy),
                        "detection_score": box.score, "face_status": status,
                        "prediction": decide(original, "person", fallback_used=fallback, config=config)})
    if len(kept) != 1:
        targets.append({"target_id": "scene", "prediction": decide(scene_predict(image), "scene", config=config)})
    return {
        "schema_version": 1, "analysis_id": str(uuid4()),
        "image_size": list(image.size), "bbox_format": "xyxy pixels, EXIF-oriented image",
        "person_detection": "detected" if kept else "none_detected",
        "person_count": len(kept), "face_count": len(faces),
        "aligned_face_count": sum(target.get("face_status") == "accepted" for target in targets),
        "person_duplicates_removed": len(duplicates),
        "target_selection_required": len(targets) > 1,
        "default_target_id": targets[0]["target_id"] if len(targets) == 1 else None,
        "targets": targets, "detection_ms": round(detect_ms, 3),
        "total_ms": round((perf_counter() - started) * 1000, 3),
    }


class LocalModels:
    def __init__(self, root, permission):
        self.root, self.permission = root, permission

    @cached_property
    def detector(self):
        return NanoDetPeople(self.root / "A30.3/nanodet.onnx")

    @cached_property
    def aligner(self):
        return YuNetAlignment(self.root / "A30/detector/yunet.onnx")

    @cached_property
    def person_model(self):
        return PersonInference(self.root / "A22/best_model.pt")

    @cached_property
    def face_model(self):
        return TransferInference(self.root / "A30/libreface.2.0.0.nupkg", self.permission,
                                 self.root / "A30.4")

    @cached_property
    def scene_model(self):
        return SceneInference(self.root / "A31.3/best_head.pt",
                              self.root / "pretrained/checkpoints/resnet18-f37072fd.pth")

    def analyze(self, content, config):
        started = perf_counter()
        result = analyze_photo(
            content, self.detector, self.aligner,
            lambda crop: self.person_model.predict_rgb_crop(crop),
            lambda face: self.face_model.predict(face),
            lambda scene: self.scene_model.predict(scene), config,
        )
        result["total_ms"] = round((perf_counter() - started) * 1000, 3)
        return result


def print_result(result):
    print(f"Kisi: {result['person_count']} | Yuz: {result['face_count']} "
          f"({result['aligned_face_count']} hizalandi) | Sure: {result['total_ms']:.1f} ms")
    if result["person_detection"] == "none_detected":
        print("Kisi tespit edilemedi. Gorselde insan bulunabilir.")
    elif result["target_selection_required"]:
        print("Bir kisi veya sahne sonucunu sec.")
    for target in result["targets"]:
        prediction = target["prediction"]
        decision = prediction["decision"]
        print(f"\n{target['target_id']} | {prediction['model_version']} "
              f"| Fallback: {'evet' if prediction['fallback_used'] else 'hayir'}")
        if "face_status" in target:
            print(f"  Yuz: {target['face_status']} | Kutu: {target['bbox']}")
        print(f"  Ozgun tahmin: {prediction['original_emotion']}")
        print("  Skorlar: " + "  ".join(f"{k}={v:.6f}" for k, v in prediction["original_scores"].items()))
        print("  Ilk iki: " + " / ".join(item["emotion"] for item in prediction["top_two"])
              + f" | Fark: {prediction['score_gap']:.6f}")
        print("  Belirsizlik: " + (", ".join(decision["reasons"]) or "yok")
              + " | Kullanici onayi gerekli")
        if decision["highlight_manual_choice"]:
            print("  Duygu secimini kendin yap.")
        print("  Oneriler: " + ", ".join(
            f"{s['source_label']} → {s['app_emotion']} ({s['mapping']})" for s in decision["suggestions"]))
        print("  Manuel: " + ", ".join(o.get("label", o["emotion"]) for o in decision["manual_options"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("photo", type=Path)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--permission", type=Path, required=True)
    parser.add_argument("--decision-config", type=Path)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--target")
    parser.add_argument("--emotion", choices=tuple(APP_COLORS))
    parser.add_argument("--feedback-file", type=Path)
    args = parser.parse_args()
    if any((args.target, args.emotion, args.feedback_file)) and not all((args.target, args.emotion, args.feedback_file)):
        parser.error("--target, --emotion and --feedback-file are used together")
    config = DecisionConfig()
    if args.decision_config:
        data = json.loads(args.decision_config.read_text(encoding="utf-8-sig"))
        if data.keys() - {"person", "scene"}:
            parser.error("Decision config keys must be person or scene")
        config = DecisionConfig(**{key: Thresholds(**value) for key, value in data.items()})
    torch.set_num_threads(4)
    torch.set_num_interop_threads(1)
    with args.photo.open("rb") as stream:
        result = LocalModels(args.artifacts, args.permission).analyze(stream.read(MAX_BYTES + 1), config)
    if args.target:
        record = feedback(result, args.target, args.emotion)
        with args.feedback_file.open("x", encoding="utf-8") as stream:
            json.dump(record, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        result["feedback"] = record
    if args.json:
        print(json.dumps(result, ensure_ascii=True, indent=2, allow_nan=False))
    else:
        print_result(result)
        if "feedback" in result:
            print(f"\nSecim: {record['final_emotion']} | Kure rengi: {record['sphere_color']}")


if __name__ == "__main__":
    main()
