"""Fixture-only A23 contracts; no real epochs, optimizer steps or EMOTIC access."""
import json
from types import SimpleNamespace

import pytest
import torch
from torch import nn
from torch.utils.data import DataLoader, Dataset

from ani_kureleri_ml import train_context as context
from ani_kureleri_ml.dataset_audit import image_sha256
from ani_kureleri_ml.emotions import EMOTION_CLASSES
from ani_kureleri_ml.metrics import classification_metrics
from ani_kureleri_ml.train import load_checkpoint, make_optimizer, run_epoch, save_checkpoint


@pytest.mark.parametrize("changes", [{"model_mode": "person"}, {"pretrained": False},
    {"freeze_backbone": False}, {"class_weighting": "none"}, {"seed": 43},
    {"learning_rate": 0.01}, {"weight_decay": 0}, {"epochs": 10}, {"patience": 4},
    {"min_delta": 0.01}, {"batch_size": 8}, {"experiment_name": "other"}])
def test_a23_fixed_policy(changes):
    with pytest.raises(ValueError):
        context.A23Config(**changes)


class PairFixture(Dataset):
    def __init__(self, split="val", invalid=None):
        self.split, self.invalid = split, invalid
    def __len__(self):
        return 2
    def __getitem__(self, index):
        person = torch.zeros(7)
        other = torch.zeros(7)
        other[index] = 4
        if self.invalid == "nan":
            other[0] = float("nan")
        if self.invalid == "shape":
            other = other[:2]
        return {"person": person, "context": other, "label": index, "split": self.split}


class PairLogits(nn.Module):
    mode = "person_context"
    def forward(self, person, context):
        return person + context


def test_context_is_actually_forwarded():
    result = context.run_train_val_epoch(PairLogits(), DataLoader(PairFixture()),
                                        nn.CrossEntropyLoss(), "cpu", progress=lambda _: None)
    assert result["accuracy"] == 1 and result["samples"] == 2


@pytest.mark.parametrize("invalid", ["nan", "shape"])
def test_invalid_context_rejected(invalid):
    with pytest.raises(ValueError, match="Context"):
        run_epoch(PairLogits(), DataLoader(PairFixture(invalid=invalid)),
                  nn.CrossEntropyLoss(), "cpu", progress=lambda _: None)


def test_a23_test_split_blocked_before_loading_or_forward():
    dataset = PairFixture("test")
    with pytest.raises(ValueError, match="test loader yasak"):
        context.make_train_val_loader(dataset, context.A23Config())
    with pytest.raises(ValueError, match="test evaluation yasak"):
        context.run_train_val_epoch(PairLogits(), DataLoader(dataset), nn.CrossEntropyLoss(), "cpu")


def test_context_checkpoint_mode_roundtrip_and_mismatch(tmp_path):
    model = nn.Linear(4, 7)
    model.mode = "person_context"
    path = tmp_path / "best.pt"
    save_checkpoint(path, model, 3, 0.25, {})
    assert load_checkpoint(path, model, "cpu")["model_mode"] == "person_context"
    model.mode = "person"
    with pytest.raises(ValueError, match="mode"):
        load_checkpoint(path, model, "cpu")


def test_real_shared_backbone_head_only():
    from ani_kureleri_ml.input_model import create_input_model
    model = create_input_model(mode="person_context", pretrained=False)
    model.train()
    optimizer = make_optimizer(model, context.A23Config())
    assert model.head.in_features == 1024
    assert sum(p.numel() for p in model.parameters() if p.requires_grad) == 7175
    assert not model.backbone.training
    assert all(not p.requires_grad for p in model.backbone.parameters())
    assert {id(p) for group in optimizer.param_groups for p in group["params"]} == {
        id(p) for p in model.head.parameters()}


def test_validation_comparison_direction():
    baseline = classification_metrics(range(7), range(7))
    candidate = classification_metrics(range(7), [2] * 7)
    result = context.compare_validation({"validation": baseline}, candidate)
    assert result["delta"]["macro_f1"] == candidate["macro_f1"] - 1
    assert result["per_class_delta"]["shame"]["recall"] == -1


@pytest.mark.parametrize("marker", ["result.json", "test_evaluation_started.json"])
def test_a23_resume_rejects_completed_or_test_output(tmp_path, marker):
    output = tmp_path / "out"
    output.mkdir()
    (output / marker).write_text("{}")
    with pytest.raises(ValueError, match="tamamlanmamış"):
        context.run_comparison(tmp_path / "data", tmp_path / "missing", output,
            tmp_path / "audit", tmp_path / "a22", context.A23Config(), resume=True)


@pytest.mark.parametrize("experiment", ["A23", "A24", "A25_123", "A25_2026"])
def test_validation_only_orchestration_never_opens_test(tmp_path, monkeypatch, experiment):
    from dataclasses import asdict
    from ani_kureleri_ml.train import A22Config
    from ani_kureleri_ml.train_effective import A24Config, run_experiment
    from ani_kureleri_ml.train_seeds import A25Config, run_seed
    config = (context.A23Config() if experiment == "A23" else A24Config() if experiment == "A24"
              else A25Config(seed=int(experiment.split("_")[1])))
    root = tmp_path / "data"
    (root / "Annotations").mkdir(parents=True)
    annotation = root / "Annotations/Annotations.mat"
    annotation.write_bytes(b"fixture annotation, not EMOTIC")
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text("fixture manifest")
    manifest_hash, annotation_hash = image_sha256(manifest), image_sha256(annotation)
    audit = tmp_path / "audit.json"
    context.write_json(audit, {"manifest_sha256": manifest_hash,
        "audit": {"invalid_bbox": 0, "cross_split_hash_groups": 0}})
    metrics = classification_metrics(range(7), range(7)) | {"loss": 1., "samples": 2106, "seconds": 0.}
    baseline = tmp_path / "a22"
    baseline.mkdir()
    from ani_kureleri_ml.config import GoruntuAyarlari
    context.write_json(baseline / "config.json", {"manifest_sha256": manifest_hash,
        "annotation_sha256": annotation_hash, "training": asdict(A22Config()),
        "effective_batch_size": 32, "normalization": asdict(GoruntuAyarlari()),
        "pretrained": {"cache_path": str(tmp_path / "pretrained/checkpoints/fixture.pth")}})
    context.write_json(baseline / "history.json", [{"epoch": 13,
        "val_macro_f1": metrics["macro_f1"], "train_macro_f1": 1.}])
    context.write_json(baseline / "final_validation.json", metrics)
    original_read = type(baseline).read_text
    def guarded_read(path, *args, **kwargs):
        assert path.name not in ("final_test.json", "test_confusion.json"), "A22 test metrics read"
        return original_read(path, *args, **kwargs)
    monkeypatch.setattr(type(baseline), "read_text", guarded_read)
    records = [SimpleNamespace(split=split, image_size=(10, 10), bbox=(0, 0, 5, 5))
               for split, count in (("train", 6366), ("val", 2106), ("test", 3771)) for _ in range(count)]
    monkeypatch.setattr(context, "load_clean_manifest", lambda *args: records)
    requested = []
    def dataset(root, manifest, split, **kwargs):
        assert split in ("train", "val"), "test Dataset created"
        requested.append(split)
        result = PairFixture(split)
        result.class_counts = dict(zip(EMOTION_CLASSES, [147, 99, 5311, 109, 337, 255, 108]))
        return result
    monkeypatch.setattr(context, "CleanManifestDataset", dataset)
    class TinyPair(nn.Module):
        def __init__(self):
            super().__init__()
            self.mode = config.model_mode
            self.backbone = nn.Linear(2, 2).eval()
            self.backbone.requires_grad_(False)
            self.head = nn.Linear(4 if self.mode == "person_context" else 2, 7)
    monkeypatch.setattr(context, "make_model", lambda _: TinyPair())
    monkeypatch.setattr(context, "verify_pretrained", lambda _: {"verified": True})
    monkeypatch.setattr(context, "available_ram_bytes", lambda: 123456)
    monkeypatch.setattr(torch.hub, "set_dir", lambda _: None)
    scores = iter([0.3, 0.2, 0.2, 0.2, 0.2, 0.2, 0.3])
    calls = []
    def fake_epoch(model, loader, criterion, device, **kwargs):
        calls.append(loader.dataset.split)
        assert loader.dataset.split in ("train", "val")
        return metrics | {"macro_f1": 0.4 if "optimizer" in kwargs else next(scores)}
    monkeypatch.setattr(context, "run_epoch", fake_epoch)
    output = tmp_path / experiment.lower()
    run = context.run_comparison if experiment == "A23" else run_experiment if experiment == "A24" else run_seed
    result = run(root, manifest, output, audit, baseline, config, progress=lambda _: None)
    assert result["epochs_completed"] == 6 and result["best_epoch"] == 1
    assert result["early_stopped"] and result["test_evaluations"] == 0
    assert not result["test_loader_created"] and not result["test_used_for_tuning"]
    assert requested == ["train", "val"]
    assert calls == ["train", "val"] * 6 + ["val"]
    assert not list(output.glob("*test*"))
    payload = torch.load(output / "best_model.pt", weights_only=True)
    assert payload["model_mode"] == config.model_mode and payload["training_state"]["version"] == 1
    assert payload["config"]["training"]["class_weighting"] == config.class_weighting
    if experiment == "A24":
        assert payload["config"]["loss_validation"]["rounded_reference_matches"]
        assert not payload["config"]["shared_backbone"]
    if experiment.startswith("A25"):
        assert payload["config"]["loss_validation"]["method"] == "inverse_sqrt"
        assert payload["config"]["training"]["seed"] == config.seed
    assert image_sha256(annotation) == annotation_hash
    # Simulate interruption after training, before final result persistence.
    # A completed history must not replay five bad epochs from the best checkpoint.
    (output / "result.json").unlink()
    calls.clear()
    def final_only(model, loader, criterion, device, **kwargs):
        assert "optimizer" not in kwargs, "Completed training was repeated"
        calls.append(loader.dataset.split)
        return metrics | {"macro_f1": 0.3}
    monkeypatch.setattr(context, "run_epoch", final_only)
    recovered = run(root, manifest, output, audit, baseline, config, resume=True, progress=lambda _: None)
    assert calls == ["val"]
    assert recovered["epochs_completed"] == 6 and recovered["best_epoch"] == 1
    assert recovered["resumed_from_epoch"] == 6
