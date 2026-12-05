"""A32.1 local FP32 ONNX exports. Run with the existing A30 ONNX runtime on PYTHONPATH."""
import argparse
from pathlib import Path
import shutil
from zipfile import ZipFile

import onnx
import torch

from .compare_transfer_photos import TransferInference
from .face_prepare import YUNET_SHA, sha
from .inference import PersonInference
from .photo_analysis import DETECTOR_SHA256
from .scene_photo import SceneInference
from .train import write_json

OPSET = 17
MODEL_FILES = {
    "a22": "a22_person.onnx",
    "scene": "a31_3_scene.onnx",
    "face_encoder": "a30_4_encoder.onnx",
    "face_head": "a30_4_head.onnx",
    "nanodet": "nanodet.onnx",
    "yunet": "yunet.onnx",
    "yunet_dynamic": "yunet_dynamic.onnx",
}


def model_metadata(path):
    model = onnx.load(path, load_external_data=False)
    onnx.checker.check_model(model, full_check=True)
    if any(value.data_location == onnx.TensorProto.EXTERNAL for value in model.graph.initializer):
        raise ValueError("Expected embedded ONNX initializers")
    initializer_names = {value.name for value in model.graph.initializer}

    def tensor(value):
        data = value.type.tensor_type
        return {"name": value.name, "dtype": onnx.TensorProto.DataType.Name(data.elem_type),
                "shape": [dim.dim_value if dim.HasField("dim_value") else dim.dim_param or None
                          for dim in data.shape.dim]}

    return {"file": path.name, "sha256": sha(path), "bytes": path.stat().st_size,
            "ir_version": model.ir_version,
            "opsets": {item.domain or "ai.onnx": item.version for item in model.opset_import},
            "inputs": [tensor(value) for value in model.graph.input if value.name not in initializer_names],
            "outputs": [tensor(value) for value in model.graph.output],
            "operators": sorted({f"{node.domain or 'ai.onnx'}:{node.op_type}" for node in model.graph.node})}


def export_model(model, shape, path, input_name="image"):
    temporary = path.with_suffix(".tmp")
    model.eval()
    with torch.inference_mode():
        torch.onnx.export(model, (torch.zeros(shape, dtype=torch.float32),), temporary,
                          input_names=[input_name], output_names=["logits"],
                          opset_version=OPSET, dynamo=False, external_data=False)
    model_metadata(temporary)
    temporary.replace(path)


def relax_yunet_shape(source, target):
    """Keep the original operators and weights, permit the A30 variable crop sizes in ORT."""
    model = onnx.load(source)
    shape = model.graph.input[0].type.tensor_type.shape
    shape.dim[2].dim_param = "height"
    shape.dim[3].dim_param = "width"
    del model.graph.value_info[:]
    for value in model.graph.output:
        value.type.tensor_type.shape.dim[1].dim_param = f"cells_{value.name.rsplit('_', 1)[1]}"
    onnx.save_model(model, target)
    model_metadata(target)


def export_all(root, output):
    output.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    target = {key: output / file for key, file in MODEL_FILES.items()}
    weights = root / "pretrained/checkpoints/resnet18-f37072fd.pth"
    a22 = root / "A22/best_model.pt"
    scene = root / "A31.3/best_head.pt"
    face_head = root / "A30.4/best_model.pt"
    package = root / "A30/libreface.2.0.0.nupkg"
    permission = root / "A30.4/permission_record.txt"
    export_model(PersonInference(a22).model, (1, 3, 224, 224), target["a22"])
    scene_model = SceneInference(scene, weights)
    export_model(torch.nn.Sequential(scene_model.encoder.model, scene_model.head),
                 (1, 3, 224, 224), target["scene"])
    del scene_model
    transfer = TransferInference(package, permission, root / "A30.4")
    export_model(transfer.head, (1, 512), target["face_head"], "features")
    with ZipFile(package) as archive:
        graph = onnx.load_model_from_string(archive.read("contentFiles/any/any/LibreFace_FE.onnx"))
    encoder = onnx.utils.Extractor(graph).extract_model([transfer.encoder.input], [transfer.encoder.output])
    if any(node.op_type == "Gemm" for node in encoder.graph.node):
        raise ValueError("Unexpected source classifier in feature encoder")
    onnx.save_model(encoder, target["face_encoder"])
    del transfer
    sources = {"nanodet": (root / "A30.3/nanodet.onnx", DETECTOR_SHA256),
               "yunet": (root / "A30/detector/yunet.onnx", YUNET_SHA)}
    for key, (source, expected) in sources.items():
        if sha(source) != expected:
            raise ValueError(f"Pinned {key} digest differs")
        shutil.copyfile(source, target[key])
    relax_yunet_shape(target["yunet"], target["yunet_dynamic"])
    write_json(output / "model_manifest.json", {
        "precision": "FP32", "scope": "local desktop research, packaging not authorized by this manifest",
        "source_sha256": {path.relative_to(root).as_posix(): sha(path)
                          for path in (weights, a22, scene, face_head, package)},
        "models": {key: model_metadata(path) for key, path in target.items()},
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=Path("ml/artifacts"))
    args = parser.parse_args()
    export_all(args.artifacts, args.artifacts / "A32.1")


if __name__ == "__main__":
    main()
