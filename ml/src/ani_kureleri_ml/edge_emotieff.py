"""Export the fixed seed 42 EmotiEffLib feature encoder and EMOTIC head for Android."""
import argparse
from pathlib import Path

import onnx
import torch

from .edge_onnx import export_model, model_metadata
from .emotieff_transfer import DIMENSION, MODEL, extract_encoder_graph
from .emotions import EMOTION_CLASSES
from .face_prepare import sha
from .train import load_checkpoint, write_json
from .transfer_stability import read_json


def export(root):
    source = root / "emotieff_transfer"
    output = source / "mobile"
    asset_dir = output / "assets" / "edge-emotieff"
    result = read_json(source / "result.json")
    protocol = result["protocol"]
    features = protocol["features"]
    checkpoint = source / "best_model.pt"
    if (protocol["seed"] != 42 or protocol["class_weighting"] != "inverse_sqrt"
            or protocol["head"] != f"linear_{DIMENSION}_to_7" or result["test_evaluations"] != 0
            or result["same_faces"]["emotiefflib_head"]["class_order"] != list(EMOTION_CLASSES)
            or sha(checkpoint) != result["best_checkpoint_sha256"]):
        raise ValueError("Expected the original seed 42 inverse-sqrt EMOTIC checkpoint")
    head = torch.nn.Linear(DIMENSION, len(EMOTION_CLASSES))
    saved = load_checkpoint(checkpoint, head, "cpu")
    if saved["config"] != protocol or saved["epoch"] != result["best_epoch"]:
        raise ValueError("Checkpoint and training result differ")

    graph, feature_name = extract_encoder_graph(source / f"{MODEL}.onnx", features["weight_sha256"])
    if feature_name != features["output"]:
        raise ValueError("Encoder output differs from the training feature cache")
    asset_dir.mkdir(parents=True, exist_ok=True)
    encoder_path = asset_dir / "emotieff_b0_encoder.onnx"
    staging = encoder_path.with_suffix(".tmp")
    onnx.save_model(graph, staging)
    model_metadata(staging)
    staging.replace(encoder_path)
    head_path = asset_dir / "emotieff_seed42_head.onnx"
    export_model(head, (1, DIMENSION), head_path, "features")
    models = {key: model_metadata(path) for key, path in (("encoder", encoder_path), ("head", head_path))}
    write_json(output / "model_manifest.json", {
        "seed": 42, "weighting": "inverse_sqrt", "best_epoch": saved["epoch"],
        "class_order": EMOTION_CLASSES, "head_checkpoint_sha256": sha(checkpoint),
        "upstream_sha256": features["weight_sha256"], "models": models,
        "face_input": {"size": features["aligned_rgb_size"], "color": "RGB", "layout": "NCHW",
                       "scale": 255, "mean": features["mean"], "std": features["std"]},
        "fusion": {"emotieff": .75, "a22": .25, "usage": "ranking only", "fallback": "a22"},
    })
    for model in models.values():
        print(model["file"], model["bytes"], model["sha256"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=Path("ml/artifacts"))
    export(parser.parse_args().artifacts)
