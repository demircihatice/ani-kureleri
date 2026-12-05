"""A26 synthetic fixtures only; no real validation dataset inference or training."""
import csv
from dataclasses import asdict
import json
from pathlib import Path

from PIL import Image
import pytest
import torch
from torch import nn
from torch.utils.data import Dataset, DataLoader

from ani_kureleri_ml import validation_errors as errors
from ani_kureleri_ml.clean_dataset import CleanRecord
from ani_kureleri_ml.config import GoruntuAyarlari
from ani_kureleri_ml.dataset_audit import image_sha256
from ani_kureleri_ml.emotions import EMOTION_CLASSES, CLASS_TO_INDEX


def prediction(identity, true, predicted, confidence=.8):
    probabilities = [(1-confidence)/6] * 7
    probabilities[CLASS_TO_INDEX[predicted]] = confidence
    return {"sample_id": identity, "true_label": true, "prediction": predicted,
            "confidence": confidence, "probabilities": probabilities}


def record(identity, label, split="val"):
    return CleanRecord(Path("unused.png"), "emotic/source/unused.png", "0"*64,
                       (0, 0, 10, 20), label, split, "source", identity, None, (20, 40))


def aligned_fixture():
    records = [record("a", "shame"), record("b", "shame"), record("c", "shame"),
               record("d", "anger"), record("e", "fear")]
    choices = {42: ["joy", "shame", "shame", "anger", "joy"],
               123: ["joy", "joy", "shame", "anger", "joy"],
               2026: ["joy", "fear", "joy", "anger", "fear"]}
    outputs = {seed: [prediction(r.sample_id, r.label, predicted, .95 if seed == 42 and r.sample_id == "a" else .8)
                       for r, predicted in zip(records, choices[seed])] for seed in errors.SEEDS}
    return errors.align_predictions(records, outputs)


def test_validation_manifest_skips_train_test_before_path_resolution(tmp_path, monkeypatch):
    image = tmp_path / "emotic/source/person.png"
    image.parent.mkdir(parents=True)
    Image.new("RGB", (20, 40), "white").save(image)
    valid = {"split": "val", "sample_id": "one", "label": "shame", "image_path": "emotic/source/person.png",
        "source": "source", "image_hash": image_sha256(image), "bbox": [0, 0, 10, 20],
        "cleaned_bbox": [0, 0, 10, 20], "image_size": [20, 40]}
    manifest = tmp_path / "manifest.jsonl"
    rows = [{"split": split, "image_path": "../must_not_resolve", "label": "invalid"} for split in ("train", "test")]
    manifest.write_text('\n'.join(json.dumps(row) for row in rows + [valid]))
    original = errors.resolve_image_path
    called = []
    def guarded(root, path):
        assert path == valid["image_path"]
        called.append(path)
        return original(root, path)
    monkeypatch.setattr(errors, "resolve_image_path", guarded)
    result = errors.load_validation_records(tmp_path, manifest)
    assert len(result) == 1 and result[0].split == "val" and called == [valid["image_path"]]
    manifest.write_text(json.dumps(valid) + '\n' + json.dumps(valid))
    with pytest.raises(ValueError, match="kimlik"):
        errors.load_validation_records(tmp_path, manifest)


class TinyValidation(Dataset):
    split = "val"
    def __len__(self):
        return 3
    def __getitem__(self, index):
        person = torch.zeros(7)
        person[index] = 4
        return {"person": person, "label": index, "split": self.split, "sample_id": str(index)}


class ReadOnlyModel(nn.Module):
    mode = "person"
    def __init__(self):
        super().__init__()
        self.scale = nn.Parameter(torch.ones(1))
    def forward(self, person):
        assert not self.training and not torch.is_grad_enabled()
        assert not self.scale.requires_grad
        return person * self.scale


def test_inference_eval_no_grad_no_parameter_updates():
    model = ReadOnlyModel()
    before = errors.state_digest(model)
    result = errors.infer_validation(model, errors.make_validation_loader(TinyValidation(), 2), "cpu", progress=lambda _: None)
    assert len(result) == 3 and [r["prediction"] for r in result] == list(EMOTION_CLASSES[:3])
    assert all(sum(r["probabilities"]) == pytest.approx(1) for r in result)
    assert errors.state_digest(model) == before and model.scale.grad is None


@pytest.mark.parametrize("representation", ["tuples", "lists", "wrong_norm", "wrong_seed"])
def test_checkpoint_normalization_representation_not_values(representation):
    normalization = asdict(GoruntuAyarlari())
    if representation == "lists":
        normalization = json.loads(json.dumps(normalization))
    elif representation == "wrong_norm":
        normalization["mean"] = [0., 0., 0.]
    payload = {"config": {"training": {"seed": 42 if representation == "wrong_seed" else 123,
        "pretrained": True, "freeze_backbone": True, "class_weighting": "inverse_sqrt", "batch_size": 32},
        "normalization": normalization, "manifest_sha256": "manifest", "annotation_sha256": "annotation"}}
    if representation.startswith("wrong"):
        with pytest.raises(ValueError, match="metadata"):
            errors.verify_inference_metadata(payload, 123, "manifest", "annotation")
    else:
        errors.verify_inference_metadata(payload, 123, "manifest", "annotation")


@pytest.mark.parametrize("split", ["train", "test"])
def test_inference_and_loader_block_non_validation(split):
    dataset = TinyValidation()
    dataset.split = split
    with pytest.raises(ValueError, match="yalnız validation"):
        errors.make_validation_loader(dataset)
    with pytest.raises(ValueError, match="yalnız val"):
        errors.infer_validation(ReadOnlyModel(), DataLoader(dataset), "cpu")


def test_confusion_normalization_top_errors_agreement_consensus():
    rows = aligned_fixture()
    result = errors.analyze_rows(rows)
    shame = result["seed_agreement"]["shame"]
    assert shame["correct_count"] == {"3": 0, "2": 1, "1": 1, "0": 1}
    assert shame["unique_predictions"]["3"]["count"] == 1
    assert result["consensus_confusion"]["shame"] == {
        "support": 3, "correct_consensus": 1, "wrong_consensus": 1, "no_consensus": 1}
    assert rows[1]["majority_prediction"] is None
    seed42 = result["minority_confusions"]["42"]
    assert seed42["counts"][CLASS_TO_INDEX["shame"]][CLASS_TO_INDEX["joy"]] == 1
    assert sum(seed42["row_normalized_percentages"][CLASS_TO_INDEX["shame"]]) == pytest.approx(100)
    assert seed42["classes"]["shame"]["top_wrong"] == [{"prediction": "joy", "count": 1, "percentage": 100/3}]
    assert seed42["classes"]["shame"]["joy_prediction_percentage"] == pytest.approx(100/3)
    assert all(value == 0 for value in seed42["row_normalized_percentages"][CLASS_TO_INDEX["joy"]])


def test_confidence_correct_wrong_and_high_confidence_minorities():
    result = errors.analyze_rows(aligned_fixture())["confidence_analysis"]["pooled"]
    assert result["correct"]["n"] == 7 and result["incorrect"]["n"] == 8
    assert result["correct"]["mean"] == pytest.approx(.8)
    assert result["incorrect"]["mean"] == pytest.approx((.95+7*.8)/8)
    assert result["incorrect"]["median"] == .8
    assert result["minority_high_confidence_total"] == 1
    assert result["top_high_confidence_minority_errors"][0]["sample_id"] == "a"


@pytest.mark.parametrize("invalid", ["order", "label", "nan", "probability", "test"])
def test_alignment_rejects_mismatched_cached_predictions(invalid):
    records = [record("one", "shame")]
    outputs = {seed: [prediction("one", "shame", "joy")] for seed in errors.SEEDS}
    if invalid == "order":
        outputs[42][0]["sample_id"] = "other"
    elif invalid == "label":
        outputs[42][0]["true_label"] = "anger"
    elif invalid == "nan":
        outputs[42][0]["confidence"] = float("nan")
    elif invalid == "probability":
        outputs[42][0]["probabilities"][0] = .9
    else:
        records[0] = record("one", "shame", "test")
    with pytest.raises(ValueError):
        errors.align_predictions(records, outputs)


def test_bbox_ratio_linear_quantiles_and_empty_groups():
    result = errors.descriptive([0, .2, .4, .6])
    assert result == pytest.approx({"n": 4, "mean": .3, "median": .3, "q25": .15, "q75": .45})
    assert errors.descriptive([])["mean"] is None
    rows = aligned_fixture()
    assert rows[0]["bbox_area_ratio"] == .25
    analysis = errors.analyze_rows(rows)["bbox_analysis"]["classes"]
    assert analysis["shame"]["all"]["n"] == 3
    assert analysis["joy"]["all"]["n"] == 0


def test_audit_selection_geometry_coverage_counts_and_determinism():
    rows = []
    for label, wrong, correct in (("shame", 12, 1), ("anger", 6, 4)):
        rows.extend({"sample_id": f"{label}-w-{i}", "true_label": label, "correct_count": 0,
                     "bbox_area_ratio": i/100} for i in range(wrong))
        rows.extend({"sample_id": f"{label}-c-{i}", "true_label": label, "correct_count": 1,
                     "bbox_area_ratio": i/100} for i in range(correct))
    selected = errors.select_audit(rows)
    assert selected == errors.select_audit(list(reversed(rows)))
    assert len(selected) == 19
    assert sum(r["true_label"] == "shame" and r["audit_group"] == "all_wrong" for r in selected) == 10
    assert len({r["sample_id"] for r in selected}) == len(selected)


def test_shame_csv_and_visual_grid_do_not_modify_input(tmp_path):
    rows = aligned_fixture()
    csv_path = tmp_path / "shame.csv"
    errors.export_shame_csv(rows, csv_path)
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        exported = list(csv.DictReader(stream))
    assert len(exported) == 3 and exported[1]["majority_prediction"] == "no_consensus"
    assert json.loads(exported[0]["bbox"]) == [0, 0, 10, 20]
    image = tmp_path / "image.png"
    Image.new("RGB", (20, 40), "#336699").save(image)
    digest = image_sha256(image)
    original = CleanRecord(image, "emotic/source/image.png", digest, (0, 0, 10, 20), "shame", "val",
                           "source", "a", None, (20, 40))
    selection = [rows[0] | {"audit_group": "all_wrong"}]
    exported = errors.export_visual_audit(selection, [original], tmp_path / "audit")
    with Image.open(tmp_path / exported[0]["person_crop_file"]) as crop:
        assert crop.size == (10, 20) and crop.getpixel((0, 0)) == (51, 102, 153)
    assert (tmp_path / "audit/shame_page_1.png").is_file()
    assert image_sha256(image) == digest
