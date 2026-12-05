"""Run the A31.3 scene model locally on a single full photograph."""
import argparse
import json
from pathlib import Path
import time

from PIL import Image, ImageOps
import torch

from .emoset_prepare import APP_MAPPING, MAX_PIXELS, SCENE_CLASSES
from .face_control import ImageNetEncoder
from .scene_train import ARTIFACTS, CPU_THREADS, WEIGHTS


class SceneInference:
    def __init__(self, checkpoint, weights):
        self.encoder = ImageNetEncoder(weights)
        payload = torch.load(checkpoint, map_location="cpu", weights_only=True)
        trained_encoder = payload["config"]["encoder"]
        if (payload["config"]["experiment"] != "A31.3 scene linear head"
                or payload["class_names"] != list(SCENE_CLASSES)
                or any(trained_encoder.get(k) != v for k, v in self.encoder.config.items())):
            raise ValueError("The checkpoint does not match the A31.3 scene encoder")
        self.best_epoch = payload["epoch"]
        self.head = torch.nn.Linear(512, len(SCENE_CLASSES)).eval().requires_grad_(False)
        self.head.load_state_dict(payload["model_state_dict"], strict=True)

    @torch.inference_mode()
    def predict(self, image):
        probabilities = self.head(torch.from_numpy(self.encoder.encode([image]))).softmax(dim=1)[0]
        if not torch.isfinite(probabilities).all():
            raise ValueError("Nonfinite scene probabilities")
        index = int(probabilities.argmax())
        return {"emotion": SCENE_CLASSES[index], "confidence": float(probabilities[index]),
                "probabilities": dict(zip(SCENE_CLASSES, probabilities.tolist())),
                "model_version": "A31.3"}


def analyze(photo, checkpoint, weights):
    started = time.perf_counter()
    model = SceneInference(checkpoint, weights)
    with Image.open(photo) as source:
        if source.width * source.height > MAX_PIXELS:
            raise ValueError(f"Photo exceeds {MAX_PIXELS} pixels")
        image = ImageOps.exif_transpose(source).convert("RGB")
    probabilities = model.predict(image)["probabilities"]
    scores = [{"scene_label": label, "score": float(score), "app_emotion": APP_MAPPING.get(label)}
              for label, score in probabilities.items()]
    top = sorted(scores, key=lambda item: item["score"], reverse=True)[:2]
    return {"method": "A31.3 full-image scene analysis", "best_epoch": model.best_epoch,
            "scores": scores, "top_two": top, "score_gap": top[0]["score"] - top[1]["score"],
            "unmapped_scene_labels": [label for label in SCENE_CLASSES if label not in APP_MAPPING],
            "elapsed_seconds": time.perf_counter() - started}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("photo", type=Path)
    parser.add_argument("--checkpoint", type=Path, default=ARTIFACTS / "A31.3/best_head.pt")
    parser.add_argument("--weights", type=Path, default=WEIGHTS)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    torch.set_num_threads(CPU_THREADS)
    torch.set_num_interop_threads(1)
    result = analyze(args.photo, args.checkpoint, args.weights)
    if args.json:
        print(json.dumps(result, indent=2))
        return
    print(result["method"])
    for item in result["scores"]:
        mapping = item["app_emotion"] or "eslesme yok"
        print(f"{item['scene_label']:12} {item['score']:.6f}  {mapping}")
    print("Ilk iki: " + " / ".join(item["scene_label"] for item in result["top_two"]))
    print(f"Skor farki: {result['score_gap']:.6f}")
    print(f"Islem suresi: {result['elapsed_seconds']:.3f} s")


if __name__ == "__main__":
    main()
