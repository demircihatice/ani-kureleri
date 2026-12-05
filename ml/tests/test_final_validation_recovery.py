"""Final validation recovery using metric fixtures, no model training."""
import pytest

from ani_kureleri_ml.train import BestValidation, write_json
from ani_kureleri_ml.train_context import A23Config, completed_training_history


def history_fixture(scores):
    selection = BestValidation()
    history = []
    for epoch, score in enumerate(scores, 1):
        best, _ = selection.update(score)
        history.append({"epoch": epoch, "val_macro_f1": score, "val": {"macro_f1": score},
            "train_macro_f1": .4, "train": {"macro_f1": .4},
            "best_checkpoint_updated": best, "patience_used": selection.bad_epochs})
    return history


def test_incomplete_training_keeps_normal_resume(tmp_path):
    path = tmp_path / "history.json"
    write_json(path, history_fixture([.3, .2, .2]))
    assert completed_training_history(path, {}, A23Config()) is None


def test_max_epochs_finished_without_early_stop(tmp_path):
    history = history_fixture([.1 + n * .01 for n in range(20)])
    path = tmp_path / "history.json"
    write_json(path, history)
    payload = {"epoch": 20, "validation_macro_f1": history[-1]["val_macro_f1"],
               "training_state": {"history": history}}
    _, recovered = completed_training_history(path, payload, A23Config())
    assert len(recovered) == 20


def test_history_after_early_stop_or_changed_prefix_rejected(tmp_path):
    path = tmp_path / "history.json"
    history = history_fixture([.3] + [.2] * 6)
    write_json(path, history)
    with pytest.raises(ValueError, match="history"):
        completed_training_history(path, {}, A23Config())
    history = history_fixture([.3] + [.2] * 5)
    write_json(path, history)
    payload = {"epoch": 1, "validation_macro_f1": .3, "training_state": {"history": []}}
    with pytest.raises(ValueError, match="checkpoint"):
        completed_training_history(path, payload, A23Config())
