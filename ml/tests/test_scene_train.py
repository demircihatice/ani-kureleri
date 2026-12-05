from collections import Counter
from dataclasses import replace
from io import BytesIO
import json
from zipfile import ZipFile

import numpy as np
from PIL import Image
import pytest
import torch

from ani_kureleri_ml import scene_train


def test_scene_manifest_and_cache_require_explicit_review(tmp_path, monkeypatch):
    monkeypatch.setattr(scene_train, "TARGETS", {
        split: dict.fromkeys(scene_train.SCENE_CLASSES, 1) for split in scene_train.SPLITS
    })
    clean = tmp_path / "clean.jsonl"
    archive = tmp_path / "data.zip"
    rows = []
    with ZipFile(archive, "w") as package:
        for member in ("info.json", "train.json", "val.json", "test.json"):
            package.writestr(member, b"{}")
        for split in scene_train.SPLITS:
            for i, label in enumerate(scene_train.SCENE_CLASSES):
                idx = len(rows)
                identity = f"{split}-{i}"
                path = f"image/{identity}.jpg"
                image = BytesIO()
                Image.new("RGB", (16, 16), (idx * 15, 0, 0)).save(image, format="JPEG")
                raw = image.getvalue()
                package.writestr(path, raw)
                rows.append({"split": split, "split_row": i, "sample_id": identity, "scene_label": label,
                             "image_member": path, "image_sha256": scene_train.digest(raw),
                             "pixel_sha256": identity, "dhash": "0000000000000000" if split == "train"
                             else "ffffffffffffffff", "width": 16, "height": 16})
    clean.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    candidates = [row | {"review_id": row["sample_id"]} for row in rows]
    (tmp_path / "candidates.json").write_text(json.dumps({
        "source": {"manifest_sha256": scene_train.sha(clean)},
        "classes": scene_train.SCENE_CLASSES, "candidates": candidates,
    }), encoding="utf-8")
    decisions_path = tmp_path / "decisions.json"
    decisions = {row["review_id"]: "accept" for row in candidates}
    decisions["val-0"] = "uncertain"
    decisions_path.write_text(json.dumps(decisions), encoding="utf-8")
    with pytest.raises(ValueError, match="class counts"):
        scene_train.pilot_manifest(tmp_path, clean)
    assert not (tmp_path / "pilot_manifest.json").exists()
    decisions["val-0"] = "accept"
    decisions_path.write_text(json.dumps(decisions), encoding="utf-8")
    saved = decisions_path.read_bytes()
    manifest = scene_train.pilot_manifest(tmp_path, clean)
    assert decisions_path.read_bytes() == saved
    assert Counter(row["split"] for row in manifest["samples"]) == {"train": 8, "val": 8}

    class Encoder:
        config = {"weight_sha256": "fixture"}
        encoded = 0

        def encode(self, images):
            self.encoded += len(images)
            return np.ones((len(images), 512), dtype=np.float32)

    encoder = Encoder()
    first, _, _ = scene_train.extract(archive, tmp_path, manifest, encoder)
    resumed, _, _ = scene_train.extract(archive, tmp_path, manifest, encoder)
    assert encoder.encoded == 16
    assert torch.equal(first["val"].tensors[0], resumed["val"].tensors[0])


def test_scene_metrics_retain_eighth_class():
    true = torch.arange(8)
    result = scene_train.classification_metrics(true, true, classes=scene_train.SCENE_CLASSES)
    assert result["macro_f1"] == 1
    assert result["balanced_accuracy"] == 1
    assert result["per_class"]["sadness"]["support"] == 1


def test_scene_resume_uses_last_epoch_and_keeps_best(tmp_path, monkeypatch):
    monkeypatch.setattr(scene_train, "CONFIG", replace(scene_train.CONFIG, epochs=2))
    monkeypatch.setattr(scene_train, "peak_ram", lambda: 123)
    labels = torch.arange(8)
    dataset = torch.utils.data.TensorDataset(torch.eye(512)[:8], labels)
    datasets = {"train": dataset, "val": dataset}
    uninterrupted = tmp_path / "uninterrupted"
    interrupted = tmp_path / "interrupted"
    uninterrupted.mkdir()
    interrupted.mkdir()
    expected = scene_train.fit(uninterrupted, datasets, {}, 0)

    save = scene_train.save

    def save_then_pause(path, payload):
        save(path, payload)
        if path.name == "last_head.pt":
            (interrupted / "PAUSE").touch()

    monkeypatch.setattr(scene_train, "save", save_then_pause)
    assert scene_train.fit(interrupted, datasets, {}, 0) is None
    (interrupted / "PAUSE").unlink()
    monkeypatch.setattr(scene_train, "save", save)
    actual = scene_train.fit(interrupted, datasets, {}, 0)
    assert actual["epochs_completed"] == 2
    assert actual["best_epoch"] == expected["best_epoch"]
    assert actual["best_validation"] == expected["best_validation"]
    expected_state = torch.load(uninterrupted / "last_head.pt", weights_only=True)["model_state_dict"]
    actual_state = torch.load(interrupted / "last_head.pt", weights_only=True)["model_state_dict"]
    assert all(torch.equal(value, actual_state[key]) for key, value in expected_state.items())
