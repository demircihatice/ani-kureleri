"""A25 fixtures only: aggregate, source validation, copying and orchestration; no training."""
from dataclasses import asdict
import json
from pathlib import Path

import pytest
import torch

from ani_kureleri_ml import train_seeds as seeds
from ani_kureleri_ml.config import GoruntuAyarlari
from ani_kureleri_ml.dataset_audit import image_sha256
from ani_kureleri_ml.emotions import EMOTION_CLASSES
from ani_kureleri_ml.train import A22Config, write_json


@pytest.mark.parametrize("changes", [{"seed": 1}, {"batch_size": 16}, {"epochs": 10},
    {"model_mode": "person_context"}, {"class_weighting": "effective_number"},
    {"learning_rate": 0.01}, {"freeze_backbone": False}, {"pretrained": False}, {"patience": 4}])
def test_fixed_a22_protocol(changes):
    with pytest.raises(ValueError, match="A25"):
        seeds.A25Config(**changes)


@pytest.mark.parametrize("seed", [42, 123, 2026])
def test_only_seed_and_name_differ(seed):
    original, candidate = asdict(A22Config()), asdict(seeds.A25Config(seed=seed))
    assert {key for key in candidate if candidate[key] != original[key]} == (
        {"experiment_name"} if seed == 42 else {"experiment_name", "seed"})


def row(seed, score):
    return {"seed": seed, "macro_f1": score, "accuracy": score, "balanced_accuracy": score,
        "per_class": {name: {"f1": score if name != "shame" else 0., "recall": 0., "support": 1}
                      for name in EMOTION_CLASSES}}


def test_aggregate_sample_std_no_hidden_threshold():
    result = seeds.aggregate_seeds([row(2026, .3), row(42, .1), row(123, .2)])
    assert list(result["seeds"]) == ["42", "123", "2026"]
    for name in ("macro_f1", "accuracy", "balanced_accuracy"):
        assert result["aggregate"][name] == pytest.approx({"mean": .2, "std": .1, "min": .1, "max": .3})
    assert result["per_class_f1"]["anger"]["std"] == pytest.approx(.1)
    assert result["per_class_f1"]["shame"]["mean"] == 0
    assert result["shame_all_zero"] and result["test_evaluations"] == 0
    assert "ddof=1" in result["std_definition"]


def test_shame_nonzero_seed_is_not_lost():
    rows = [row(seed, .2) for seed in seeds.SEEDS]
    rows[1]["per_class"]["shame"].update(f1=.05, recall=.1)
    result = seeds.aggregate_seeds(rows)
    assert not result["shame_all_zero"]
    assert result["shame"]["123"] == {"f1": .05, "recall": .1}
    assert result["shame"]["42"]["f1"] == 0


@pytest.mark.parametrize("kind", ["missing", "duplicate", "nan", "support", "classes"])
def test_invalid_aggregate_rejected(kind):
    rows = [row(seed, .2) for seed in seeds.SEEDS]
    if kind == "missing":
        rows.pop()
    elif kind == "duplicate":
        rows[2]["seed"] = 123
    elif kind == "nan":
        rows[1]["macro_f1"] = float("nan")
    elif kind == "support":
        rows[1]["per_class"]["joy"]["support"] = 2
    else:
        del rows[1]["per_class"]["anger"]
    with pytest.raises(ValueError):
        seeds.aggregate_seeds(rows)


def test_seed42_never_retrained(tmp_path):
    with pytest.raises(ValueError, match="tekrar training yasak"):
        seeds.run_seed(tmp_path, tmp_path, tmp_path, tmp_path, tmp_path, seeds.A25Config(seed=42))


def fixture_a22(tmp_path):
    root = tmp_path / "data"
    (root / "Annotations").mkdir(parents=True)
    (root / "Annotations/Annotations.mat").write_bytes(b"fixture annotation only")
    manifest, audit, reference = tmp_path / "manifest", tmp_path / "audit.json", tmp_path / "A22"
    manifest.write_text("fixture manifest")
    reference.mkdir()
    cache = tmp_path / "cache/checkpoints/fixture.pth"
    cache.parent.mkdir(parents=True)
    cache.write_bytes(b"fixture cached weights")
    counts = dict(zip(EMOTION_CLASSES, [147, 99, 5311, 109, 337, 255, 108]))
    from ani_kureleri_ml.training_protocol import make_loss
    snapshot = {"training": asdict(A22Config()), "effective_batch_size": 32,
        "normalization": asdict(GoruntuAyarlari()), "counts": {"train": 6366, "val": 2106, "test": 3771},
        "manifest_sha256": image_sha256(manifest), "annotation_sha256": image_sha256(root / "Annotations/Annotations.mat"),
        "train_class_counts": counts, "class_weights": make_loss(A22Config(), counts).weight.tolist(),
        "pretrained": {"verified": True, "cache_path": str(cache), "sha256": image_sha256(cache)}}
    snapshot = json.loads(json.dumps(snapshot))
    validation = {"samples": 2106, "loss": 1., "macro_f1": .2, "accuracy": .8, "balanced_accuracy": .2,
        "per_class": row(42, .2)["per_class"]}
    history = [{"epoch": 1, "val_macro_f1": .2, "train_macro_f1": .3}]
    write_json(reference / "config.json", snapshot)
    write_json(reference / "history.json", history)
    write_json(reference / "final_validation.json", validation)
    (reference / "validation_confusion.png").write_bytes(b"fixture png bytes copied only")
    write_json(reference / "validation_confusion.json", {})
    torch.save({"class_names": list(EMOTION_CLASSES), "model_mode": "person", "epoch": 1,
        "validation_macro_f1": .2, "config": snapshot,
        "model_state_dict": {"head.weight": torch.zeros(7, 512), "head.bias": torch.zeros(7)}},
        reference / "best_model.pt")
    write_json(audit, {"manifest_sha256": snapshot["manifest_sha256"],
                      "audit": {"invalid_bbox": 0, "cross_split_hash_groups": 0}})
    return root, manifest, audit, reference, snapshot


def test_reuse_seed42_hash_checked_and_no_test_file_access(tmp_path, monkeypatch):
    root, manifest, audit, reference, original = fixture_a22(tmp_path)
    actual_read = Path.read_text
    touched = []
    def guarded(path, *args, **kwargs):
        if path.parent == reference:
            assert path.name not in ("result.json", "final_test.json", "test_confusion.json")
            touched.append(path.name)
        return actual_read(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", guarded)
    snapshot, provenance, best = seeds.verify_a22(root, manifest, audit, reference, seeds.A25Config())
    result = seeds.reuse_seed42(reference, tmp_path / "A25/seed_42", snapshot, provenance, best)
    summary = seeds.read_seed(tmp_path / "A25/seed_42", 42, snapshot, provenance)
    assert summary["macro_f1"] == .2 and summary["best_epoch"] == 1
    assert result["test_evaluations"] == 0
    assert image_sha256(tmp_path / "A25/seed_42/best_model.pt") == image_sha256(reference / "best_model.pt")
    assert not list((tmp_path / "A25/seed_42").glob("*test*"))
    (tmp_path / "A25/seed_42/history.json").write_text("[]")
    with pytest.raises(ValueError, match="kopyası değişmiş"):
        seeds.read_seed(tmp_path / "A25/seed_42", 42, snapshot, provenance)


@pytest.mark.parametrize("kind", ["manifest", "annotation", "config", "checkpoint"])
def test_a22_reuse_incompatible_source_rejected(tmp_path, kind):
    root, manifest, audit, reference, snapshot = fixture_a22(tmp_path)
    if kind == "manifest":
        manifest.write_text("changed")
    elif kind == "annotation":
        (root / "Annotations/Annotations.mat").write_bytes(b"changed fixture")
    elif kind == "config":
        snapshot["training"]["batch_size"] = 16
        write_json(reference / "config.json", snapshot)
    else:
        payload = torch.load(reference / "best_model.pt", weights_only=True)
        payload["model_mode"] = "person_context"
        torch.save(payload, reference / "best_model.pt")
    with pytest.raises(ValueError):
        seeds.verify_a22(root, manifest, audit, reference, seeds.A25Config())


def test_orchestration_independent_order_resume_without_training(tmp_path, monkeypatch):
    root, manifest, audit, reference, snapshot = fixture_a22(tmp_path)
    calls = []
    def fake_run(root, manifest, directory, audit, reference, config, **kwargs):
        directory.mkdir()
        calls.append((config.seed, kwargs["resume"]))
        write_json(directory / "result.json", {"fixture": True})
    actual_read_seed = seeds.read_seed
    def fake_read(directory, seed, snapshot, provenance):
        if seed == 42:
            return actual_read_seed(directory, seed, snapshot, provenance)
        return row(seed, .2) | {"checkpoint": str(directory / "best_model.pt")}
    monkeypatch.setattr(seeds, "run_seed", fake_run)
    monkeypatch.setattr(seeds, "read_seed", fake_read)
    output = tmp_path / "A25"
    result = seeds.run_all(root, manifest, output, audit, reference, seeds.A25Config(), progress=lambda _: None)
    assert calls == [(123, False), (2026, False)]
    assert result["test_evaluations"] == 0 and result["inputs_unchanged"]
    calls.clear()
    repeated = seeds.run_all(root, manifest, output, audit, reference, seeds.A25Config(), resume=True, progress=lambda _: None)
    assert calls == [] and repeated == result


@pytest.mark.parametrize("invalid", [None, "gap", "seed", "checkpoint", "test"])
def test_completed_seed_metadata_guard(tmp_path, invalid):
    _, _, _, reference, baseline = fixture_a22(tmp_path)
    baseline["environment"] = {"device": "cpu"}
    config = json.loads(json.dumps(baseline))
    config.update(training=asdict(seeds.A25Config(seed=123)), trainable_parameters=3591)
    directory = tmp_path / "seed_123"
    directory.mkdir()
    validation = json.loads((reference / "final_validation.json").read_text())
    history = [{"epoch": 1, "val_macro_f1": .2, "train_macro_f1": .3}]
    payload = torch.load(reference / "best_model.pt", weights_only=True)
    payload["config"] = config
    result = {"best_epoch": 1, "epochs_completed": 1, "best_validation": validation,
        "best_epoch_train_macro_f1": .3, "train_val_macro_f1_gap": .3-.2,
        "counts": {"train": 6366, "val": 2106}, "test_evaluations": 0,
        "test_loader_created": False, "test_used_for_tuning": False,
        "backbone_unchanged": True, "inputs_unchanged": True, "nan_inf_found": False}
    if invalid == "gap":
        result["train_val_macro_f1_gap"] = 0
    elif invalid == "seed":
        config["training"]["seed"] = 2026
    elif invalid == "checkpoint":
        payload["model_mode"] = "person_context"
    elif invalid == "test":
        result["test_evaluations"] = 1
    torch.save(payload, directory / "best_model.pt")
    write_json(directory / "config.json", config)
    write_json(directory / "history.json", history)
    write_json(directory / "result.json", result)
    if invalid:
        with pytest.raises(ValueError):
            seeds.read_seed(directory, 123, baseline, {})
    else:
        assert seeds.read_seed(directory, 123, baseline, {})["macro_f1"] == .2
