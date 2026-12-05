"""A24 fixture contracts; no real training or dataset dependency."""
from dataclasses import asdict

import pytest
import torch
from torch import nn

from ani_kureleri_ml.emotions import EMOTION_CLASSES
from ani_kureleri_ml.train import A22Config, load_checkpoint, save_checkpoint, write_json
from ani_kureleri_ml.train_context import make_train_val_loader, run_train_val_epoch
from ani_kureleri_ml.train_effective import A24Config, run_experiment, validate_effective_loss
from ani_kureleri_ml.training_protocol import make_loss


COUNTS = dict(zip(EMOTION_CLASSES, [147, 99, 5311, 109, 337, 255, 108]))


@pytest.mark.parametrize("changes", [{"model_mode": "person_context"}, {"class_weighting": "inverse_sqrt"},
    {"effective_number_beta": 0.99}, {"batch_size": 16}, {"seed": 43}, {"learning_rate": 0.01},
    {"weight_decay": 0}, {"epochs": 19}, {"patience": 4}, {"min_delta": 0.01},
    {"freeze_backbone": False}, {"pretrained": False}, {"cpu_threads": 2}, {"num_workers": 1}])
def test_a24_only_weighting_changes(changes):
    with pytest.raises(ValueError, match="A24"):
        A24Config(**changes)


def test_effective_loss_reference_class_order_device_dtype():
    config = A24Config()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    criterion = make_loss(config, COUNTS).to(device=device, dtype=torch.float32)
    verification = validate_effective_loss(criterion, COUNTS)
    assert verification["class_order"] == list(EMOTION_CLASSES)
    assert criterion.weight.device == device and criterion.weight.dtype == torch.float32
    assert criterion.weight.sum().item() == pytest.approx(7.)
    assert criterion.weight[2].item() == pytest.approx(0.151943, abs=1e-6)
    difference = {key for key in asdict(config) if asdict(config)[key] != asdict(A22Config())[key]}
    assert difference == {"class_weighting", "experiment_name"}


@pytest.mark.parametrize("invalid", ["reverse", "nan", "inverse_sqrt"])
def test_bad_class_weights_fail_before_training(invalid):
    criterion = make_loss(A24Config(), COUNTS)
    if invalid == "reverse":
        criterion.weight = criterion.weight.flip(0)
    elif invalid == "nan":
        criterion.weight[0] = float("nan")
    else:
        criterion = make_loss(A22Config(), COUNTS)
    with pytest.raises(ValueError, match="weights"):
        validate_effective_loss(criterion, COUNTS)


def test_a24_checkpoint_carries_effective_metadata(tmp_path):
    criterion = make_loss(A24Config(), COUNTS)
    snapshot = {"training": asdict(A24Config()), "class_weights": criterion.weight.tolist(),
                "loss_validation": validate_effective_loss(criterion, COUNTS)}
    path = tmp_path / "best_model.pt"
    model = nn.Linear(3, 7)
    save_checkpoint(path, model, 3, 0.2, snapshot)
    payload = load_checkpoint(path, model, "cpu")
    assert payload["model_mode"] == "person" and payload["config"] == snapshot
    assert payload["config"]["training"]["effective_number_beta"] == 0.999


def test_a24_reference_policy_drift_rejected(tmp_path):
    reference = tmp_path / "a22"
    reference.mkdir()
    changed = asdict(A22Config()) | {"batch_size": 16}
    write_json(reference / "config.json", {"training": changed, "effective_batch_size": 16})
    with pytest.raises(ValueError, match="policy farkı"):
        run_experiment(tmp_path / "root", tmp_path / "manifest", tmp_path / "a24",
                       tmp_path / "audit", reference, A24Config())


def test_person_epoch_ignores_context_and_blocks_test():
    from torch.utils.data import Dataset, DataLoader
    class PersonFixture(Dataset):
        split = "val"
        def __len__(self):
            return 1
        def __getitem__(self, index):
            return {"person": torch.tensor([0., 0., 4., 0., 0., 0., 0.]),
                    "context": torch.full((7,), float("nan")), "label": 2, "split": self.split}
    model = nn.Identity()
    model.mode = "person"
    dataset = PersonFixture()
    result = run_train_val_epoch(model, DataLoader(dataset), nn.CrossEntropyLoss(), "cpu",
                                model_mode="person", progress=lambda _: None)
    assert result["accuracy"] == 1
    dataset.split = "test"
    with pytest.raises(ValueError, match="test loader yasak"):
        make_train_val_loader(dataset, A24Config())
    with pytest.raises(ValueError, match="test evaluation yasak"):
        run_train_val_epoch(model, DataLoader(dataset), nn.CrossEntropyLoss(), "cpu", model_mode="person")
