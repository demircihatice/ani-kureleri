import json
from types import SimpleNamespace

from PIL import Image
import pytest
import torch
from torch import nn
from torch.utils.data import Dataset, DataLoader, RandomSampler, SequentialSampler

from ani_kureleri_ml.emotions import EMOTION_CLASSES
from ani_kureleri_ml.input_model import create_input_model
from ani_kureleri_ml.metrics import classification_metrics
from ani_kureleri_ml.training_protocol import make_loss
from ani_kureleri_ml.train import (A22Config, BestValidation, environment, load_checkpoint,
    make_optimizer, make_split_loader, run_epoch, save_checkpoint, save_confusion, write_json,
    capture_training_state, restore_training_state, run_training)


@pytest.mark.parametrize("changes", [{"model_mode": "person_context"}, {"pretrained": False},
    {"freeze_backbone": False}, {"class_weighting": "none"}, {"batch_size": 8}, {"epochs": 21}])
def test_a22_sinirlarini_koru(changes):
    with pytest.raises(ValueError):
        A22Config(**changes)


def test_best_macro_f1_early_stopping():
    selection = BestValidation(patience=3)
    outcomes = [selection.update(score) for score in (0.1, 0.3, 0.25, 0.2, 0.19)]
    assert outcomes == [(True, False), (True, False), (False, False), (False, False), (False, True)]
    assert selection.best == 0.3


def test_min_delta_best_checkpointi_gizlemez():
    selection = BestValidation(min_delta=0.0001)
    selection.update(0.3)
    assert selection.update(0.30005) == (True, False)
    assert selection.best == 0.30005 and selection.bad_epochs == 1
    selection.update(0.30015)
    assert selection.bad_epochs == 0


@pytest.mark.parametrize("score", [float("nan"), float("inf"), -1, 2])
def test_gecersiz_val_skoru(score):
    with pytest.raises(ValueError):
        BestValidation().update(score)


def test_checkpoint_save_load_finite_ve_config(tmp_path):
    model = nn.Linear(3, 7)
    original = {k: v.clone() for k, v in model.state_dict().items()}
    path = tmp_path / "best_model.pt"
    snapshot = {"environment": environment(torch.device("cpu")), "training": {"seed": 42}}
    save_checkpoint(path, model, 2, 0.3, snapshot)
    with torch.no_grad():
        model.weight.zero_()
    payload = load_checkpoint(path, model, torch.device("cpu"))
    assert payload["epoch"] == 2 and payload["validation_macro_f1"] == 0.3
    assert payload["class_names"] == list(EMOTION_CLASSES)
    assert payload["config"] == snapshot
    assert all(torch.equal(v, original[k]) for k, v in model.state_dict().items())
    assert not path.with_name(path.name + ".tmp").exists()


def test_checkpoint_nan_ve_yanlis_sinif_red(tmp_path):
    model, path = nn.Linear(3, 7), tmp_path / "best_model.pt"
    save_checkpoint(path, model, 1, 0.3, {})
    payload = torch.load(path, weights_only=True)
    payload["class_names"].reverse()
    torch.save(payload, path)
    with pytest.raises(ValueError, match="sınıf"):
        load_checkpoint(path, model, "cpu")
    with torch.no_grad():
        model.weight[0, 0] = float("nan")
    with pytest.raises(ValueError, match="NaN"):
        save_checkpoint(path, model, 2, 0.4, {})


def test_optimizer_yalniz_head_ve_frozen_bn():
    model = create_input_model(pretrained=False).train()
    optimizer = make_optimizer(model, A22Config())
    ids = {id(p) for group in optimizer.param_groups for p in group["params"]}
    assert ids == {id(p) for p in model.head.parameters()}
    assert not model.backbone.bn1.training
    assert all(not p.requires_grad for p in model.backbone.parameters())
    assert optimizer.defaults["lr"] == 0.001 and optimizer.defaults["weight_decay"] == 0.0001


def test_loss_weight_device_dtype():
    counts = dict(zip(EMOTION_CLASSES, [147, 99, 5311, 109, 337, 255, 108]))
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    loss = make_loss(A22Config(), counts).to(device=device, dtype=torch.float32)
    assert loss.weight.device == device and loss.weight.dtype == torch.float32
    assert loss.weight[2].item() == pytest.approx(0.1898997426)


class EvaluationFixture(Dataset):
    def __init__(self, split="val"):
        self.split = split
        self.x = torch.tensor([[4., 0., 0., 0., 0., 0., 0.],
                               [0., 4., 0., 0., 0., 0., 0.],
                               [0., 4., 0., 0., 0., 0., 0.]])
        self.y = torch.tensor([0, 1, 6])
    def __len__(self):
        return 3
    def __getitem__(self, index):
        return {"person": self.x[index], "label": self.y[index], "split": self.split}


def test_eval_epoch_weighted_loss_paydasi_ve_metrikler():
    dataset = EvaluationFixture()
    criterion = nn.CrossEntropyLoss(weight=torch.arange(1, 8).float())
    result = run_epoch(nn.Identity(), DataLoader(dataset, batch_size=2), criterion, "cpu", progress=lambda m: None)
    assert result["loss"] == pytest.approx(criterion(dataset.x, dataset.y).item(), abs=1e-6)
    expected = classification_metrics(dataset.y, dataset.x.argmax(1))
    for key in ("accuracy", "macro_f1", "balanced_accuracy"):
        assert result[key] == expected[key]
    assert result["samples"] == 3


@pytest.mark.parametrize("split", ["val", "test"])
def test_optimizer_val_testte_yasak(split):
    loader = DataLoader(EvaluationFixture(split))
    with pytest.raises(ValueError, match="train"):
        run_epoch(nn.Identity(), loader, nn.CrossEntropyLoss(), "cpu", optimizer=object())


def test_nan_logits_durdurur():
    class Broken(nn.Module):
        def forward(self, x):
            return x * float("nan")
    with pytest.raises(ValueError, match="Logits"):
        run_epoch(Broken(), DataLoader(EvaluationFixture()), nn.CrossEntropyLoss(), "cpu")


def test_split_loader_shuffle_seed():
    config = A22Config()
    assert isinstance(make_split_loader(EvaluationFixture("train"), config, "train").sampler, RandomSampler)
    for split in ("val", "test"):
        assert isinstance(make_split_loader(EvaluationFixture(split), config, split).sampler, SequentialSampler)


def test_history_serialization(tmp_path):
    path = tmp_path / "history.json"
    history = [{"epoch": 1, "train_loss": 1.2, "train_macro_f1": 0.2, "val_loss": 1.3,
                "val_macro_f1": 0.18, "val_balanced_accuracy": 0.2, "val_accuracy": 0.7}]
    write_json(path, history)
    history.append(history[0] | {"epoch": 2, "val_macro_f1": 0.22})
    write_json(path, history)
    assert json.loads(path.read_text()) == history
    assert not path.with_suffix(".json.tmp").exists()


def test_confusion_png_json(tmp_path):
    metrics = classification_metrics(list(range(7)), list(range(7)))
    save_confusion(metrics, tmp_path / "confusion", "Fixture confusion matrix")
    payload = json.loads((tmp_path / "confusion.json").read_text())
    assert payload["class_order"] == list(EMOTION_CLASSES)
    assert payload["counts"] == metrics["confusion_matrix"]
    with Image.open(tmp_path / "confusion.png") as image:
        image.verify()


def test_pretrained_dogrulama_resmi_state_ve_hash(tmp_path, monkeypatch):
    from ani_kureleri_ml import train
    from ani_kureleri_ml.dataset_audit import image_sha256
    model = SimpleNamespace(backbone=nn.Linear(3, 2))
    reference = {k: v.clone() for k, v in model.backbone.state_dict().items()}
    checkpoints = tmp_path / "checkpoints"
    checkpoints.mkdir()
    sample = checkpoints / "sample"
    sample.write_bytes(b"fixture-only cached weight bytes")
    digest = image_sha256(sample)
    cache = checkpoints / f"fixture-{digest[:8]}.pth"
    sample.rename(cache)  # Yalnız fixture cache dosyası; dataset değil.
    weights = SimpleNamespace(url="https://download.pytorch.org/models/" + cache.name,
                              get_state_dict=lambda **kwargs: reference)
    monkeypatch.setattr(train, "ResNet18_Weights", SimpleNamespace(IMAGENET1K_V1=weights))
    monkeypatch.setattr(torch.hub, "get_dir", lambda: str(tmp_path))
    assert train.verify_pretrained(model)["verified"]
    reference["weight"][0, 0] += 1
    with pytest.raises(ValueError, match="Pretrained"):
        train.verify_pretrained(model)


def test_resmi_legacy_bn_counter_uyumlulugu(tmp_path, monkeypatch):
    from ani_kureleri_ml import train
    from ani_kureleri_ml.dataset_audit import image_sha256
    model = SimpleNamespace(backbone=nn.BatchNorm2d(3))
    reference = {k: v.clone() for k, v in model.backbone.state_dict().items() if not k.endswith("num_batches_tracked")}
    cache = tmp_path / "checkpoints"
    cache.mkdir()
    sample = cache / "sample"
    sample.write_bytes(b"legacy fixture")
    digest = image_sha256(sample)
    sample.rename(cache / f"fixture-{digest[:8]}.pth")
    weights = SimpleNamespace(url=f"https://download.pytorch.org/models/fixture-{digest[:8]}.pth",
                              get_state_dict=lambda **kwargs: reference)
    monkeypatch.setattr(train, "ResNet18_Weights", SimpleNamespace(IMAGENET1K_V1=weights))
    monkeypatch.setattr(torch.hub, "get_dir", lambda: str(tmp_path))
    assert train.verify_pretrained(model)["legacy_zero_bn_counters"] == ["num_batches_tracked"]
    model.backbone.num_batches_tracked += 1
    with pytest.raises(ValueError, match="Pretrained"):
        train.verify_pretrained(model)


def test_resume_optimizer_rng_ve_loader_state_weights_only(tmp_path):
    import random
    import numpy as np
    from ani_kureleri_ml.training_protocol import seed_everything
    seed_everything(42)
    model = nn.Linear(3, 7)
    config = A22Config()
    optimizer = make_optimizer(model, config)
    # Optimizer state fixture'ı; gerçek model eğitimi/optimizer.step yapılmaz.
    for p in model.parameters():
        optimizer.state[p] = {"step": torch.tensor(3.), "exp_avg": torch.ones_like(p) * 0.1,
                              "exp_avg_sq": torch.ones_like(p) * 0.2}
    train_loader = make_split_loader(EvaluationFixture("train"), config, "train")
    val_loader = make_split_loader(EvaluationFixture("val"), config, "val")
    selection = BestValidation()
    selection.update(0.3)
    history = [{"epoch": 2, "train": {"macro_f1": 0.4}}]
    state = capture_training_state(optimizer, selection, history, train_loader, val_loader)
    path = tmp_path / "best_model.pt"
    save_checkpoint(path, model, 2, 0.3, {}, training_state=state)
    expected = (random.random(), np.random.rand(), torch.rand(3),
                torch.randperm(7, generator=train_loader.generator), torch.randperm(7, generator=val_loader.generator))
    seed_everything(99)
    optimizer.param_groups[0]["lr"] = 0.9
    payload = load_checkpoint(path, model, "cpu")
    recovered, recovered_history = restore_training_state(payload, optimizer, train_loader, val_loader)
    actual = (random.random(), np.random.rand(), torch.rand(3),
              torch.randperm(7, generator=train_loader.generator), torch.randperm(7, generator=val_loader.generator))
    assert actual[:2] == expected[:2]
    assert all(torch.equal(a, b) for a, b in zip(actual[2:], expected[2:]))
    assert recovered == selection and recovered_history == history
    assert optimizer.param_groups[0]["lr"] == 0.001
    assert all(s["step"].item() == 3 for s in optimizer.state.values())


def test_eski_checkpoint_sessiz_resume_yapmaz():
    with pytest.raises(ValueError, match="optimizer/RNG"):
        restore_training_state({}, None, None, None)


@pytest.mark.parametrize("marker", ["test_evaluation_started.json", "result.json"])
def test_test_basladiktan_sonra_resume_yasak(tmp_path, marker):
    output = tmp_path / "output"
    output.mkdir()
    (output / marker).write_text("{}")
    with pytest.raises(ValueError, match="test henüz"):
        run_training(tmp_path / "dataset", tmp_path / "missing.jsonl", output,
                     tmp_path / "audit.json", A22Config(), resume=True)
