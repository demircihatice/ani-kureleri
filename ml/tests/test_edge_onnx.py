import numpy as np
import pytest
import torch

onnx = pytest.importorskip("onnx", reason="Use the existing A30 ONNX tools on PYTHONPATH")
pytest.importorskip("onnxruntime")

from ani_kureleri_ml.edge_measure import cpu_session
from ani_kureleri_ml.edge_onnx import OPSET, export_model, model_metadata, relax_yunet_shape
from ani_kureleri_ml.edge_validate import MAX_SCORE, differences, run_tensor, softmax


def test_export_logits_and_artifact_contract(tmp_path):
    linear = torch.nn.Linear(3, 4)
    with torch.no_grad():
        linear.weight.copy_(torch.eye(4, 3))
        linear.bias.copy_(torch.tensor([.2, .5, .1, -.3]))
    path = tmp_path / "head.onnx"
    export_model(linear, (1, 3), path, "features")
    meta = model_metadata(path)
    assert meta["inputs"] == [{"name": "features", "shape": [1, 3], "dtype": "FLOAT"}]
    assert meta["outputs"][0]["shape"] == [1, 4]
    assert meta["opsets"] == {"ai.onnx": OPSET}
    assert len(meta["sha256"]) == 64
    data = torch.tensor([[.5, -.3, .2]])
    with torch.no_grad():
        expected = linear(data).softmax(1)[0].numpy()
    actual = softmax(run_tensor(cpu_session(path), data.numpy()).ravel())
    stats = differences(expected, actual)
    assert stats["max_abs"] <= MAX_SCORE and stats["ordered_top2_match"]


def test_relaxed_yunet_keeps_all_operators_and_initializers(tmp_path):
    helper = onnx.helper
    shape = helper.make_tensor("shape", onnx.TensorProto.INT64, [3], [1, -1, 1])
    source_graph = helper.make_graph(
        [helper.make_node("Reshape", ["input", "shape"], ["cls_8"])], "fixture",
        [helper.make_tensor_value_info("input", onnx.TensorProto.FLOAT, [1, 3, 32, 32])],
        [helper.make_tensor_value_info("cls_8", onnx.TensorProto.FLOAT, [1, 3072, 1])],
        [shape],
    )
    source = tmp_path / "original.onnx"
    target = tmp_path / "dynamic.onnx"
    onnx.save_model(helper.make_model(source_graph, opset_imports=[helper.make_opsetid("", 11)],
                                      ir_version=7), source)
    relax_yunet_shape(source, target)
    result = onnx.load(target)
    assert list(result.graph.node) == list(source_graph.node)
    assert list(result.graph.initializer) == [shape]
    assert model_metadata(target)["inputs"][0]["shape"] == [1, 3, "height", "width"]
    value = np.ones((1, 3, 32, 64), np.float32)
    assert run_tensor(cpu_session(target), value).shape == (1, 6144, 1)


def test_parity_reports_order_and_shape_mismatch():
    stats = differences([.5, .4, .1], [.4, .5, .1])
    assert not stats["top1_match"] and not stats["ordered_top2_match"]
    with pytest.raises(ValueError, match="shapes differ"):
        differences([.5, .5], [1.])
