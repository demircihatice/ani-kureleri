from dataclasses import replace
import json
import random

import numpy as np
from PIL import Image
import pytest
import torch
from torch.utils.data import RandomSampler, SequentialSampler

from ani_kureleri_ml.clean_dataset import (CleanManifestDataset, load_clean_manifest,
                                          load_person_context)
from ani_kureleri_ml.config import TrainingConfig
from ani_kureleri_ml.data_quality import majority_baseline
from ani_kureleri_ml.dataset import DatasetFormatError, DatasetNotReadyError
from ani_kureleri_ml.dataset_audit import image_sha256
from ani_kureleri_ml.emotions import EMOTION_CLASSES
from ani_kureleri_ml.input_model import create_input_model
from ani_kureleri_ml.metrics import A20_MAJORITY_BASELINE, classification_metrics
from ani_kureleri_ml.preprocessing import PersonContextTransform
from ani_kureleri_ml.smoke import run_smoke
from ani_kureleri_ml.training_protocol import make_loaders, make_loss, make_model, seed_everything, seed_worker


@pytest.fixture
def clean_data(tmp_path):
    root = tmp_path / "dataset"
    folder = root / "emotic" / "mscoco"
    folder.mkdir(parents=True)
    rows = []
    pixels = np.arange(10 * 12 * 3, dtype=np.uint16).reshape(10, 12, 3)
    for s, split in enumerate(("train", "val", "test")):
        for c, label in enumerate(EMOTION_CLASSES):
            image = folder / f"{split}-{c}.png"
            Image.fromarray(((pixels + s * 31 + c * 17) % 256).astype(np.uint8)).save(image)
            rows.append({"image_path": image.relative_to(root).as_posix(), "image_hash": image_sha256(image),
                "bbox": [2, 1, 8, 9], "cleaned_bbox": [2, 1, 8, 9], "original_bbox": [2, 1, 8, 9],
                "image_size": [12, 10], "label": label, "split": split, "source": "mscoco", "sample_id": f"{split}:{c}"})
    manifest = tmp_path / "clean.jsonl"
    manifest.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    return root, manifest, rows


def rewrite(manifest, rows):
    manifest.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")


def test_clean_manifest_alanlari_ve_metadata(clean_data):
    root, manifest, _ = clean_data
    rows = load_clean_manifest(root, manifest)
    assert len(rows) == 21
    assert rows[0].original_bbox == (2, 1, 8, 9)
    assert rows[0].bbox == (2, 1, 8, 9) and rows[0].source == "mscoco"
    assert rows[0].image_hash == image_sha256(rows[0].image_path)


@pytest.mark.parametrize("split", ["train", "val", "test"])
def test_split_ve_yedi_sinif_mapping(clean_data, split):
    root, manifest, _ = clean_data
    dataset = CleanManifestDataset(root, manifest, split)
    assert len(dataset) == 7
    assert dataset.class_counts == dict.fromkeys(EMOTION_CLASSES, 1)
    for index in range(7):
        item = dataset[index]
        assert item["label"] == index and item["split"] == split
        assert item["sample_id"].startswith(split + ":")
        for key in ("person", "context"):
            assert item[key].shape == (3, 224, 224)
            assert item[key].dtype == torch.float32 and torch.isfinite(item[key]).all()


def test_crop_bboxa_uyar_context_tam_goruntu(clean_data):
    root, manifest, _ = clean_data
    record = load_clean_manifest(root, manifest)[0]
    person, context, bbox = load_person_context(record)
    assert bbox == (2, 1, 8, 9) and person.size == (6, 8)
    assert context.size == (12, 10) and person.mode == context.mode == "RGB"
    with Image.open(record.image_path) as image:
        assert np.array_equal(np.asarray(context), np.asarray(image))
        assert np.array_equal(np.asarray(person), np.asarray(image)[1:9, 2:8])


def test_kesirli_bbox_disina_cikmaz(clean_data):
    root, manifest, _ = clean_data
    record = replace(load_clean_manifest(root, manifest)[0], bbox=(2.2, 1.1, 8.9, 9.9))
    person, _, bbox = load_person_context(record)
    assert bbox == (3, 2, 8, 9) and person.size == (5, 7)
    with pytest.raises(DatasetFormatError, match="tam piksel"):
        load_person_context(replace(record, bbox=(2.1, 1, 2.9, 9)))


def test_cleaned_bbox_kullanilir_original_korunur(clean_data):
    root, manifest, rows = clean_data
    rows[0]["original_bbox"] = [-1, 1, 8, 9]
    rewrite(manifest, rows)
    item = CleanManifestDataset(root, manifest, "train")[0]
    assert item["original_bbox"].tolist() == [-1, 1, 8, 9]
    assert item["crop_bbox"].tolist() == [2, 1, 8, 9]


@pytest.mark.parametrize("mode", ["L", "RGBA"])
def test_rgb_donusumu(clean_data, mode):
    root, manifest, _ = clean_data
    record = load_clean_manifest(root, manifest)[0]
    Image.new(mode, (12, 10)).save(record.image_path)
    record = replace(record, image_hash=image_sha256(record.image_path))
    person, context, _ = load_person_context(record)
    assert person.mode == context.mode == "RGB"


def test_exif_bbox_eksenini_degistirmez(clean_data):
    root, manifest, _ = clean_data
    record = load_clean_manifest(root, manifest)[0]
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (12, 10)).save(record.image_path, exif=exif)
    record = replace(record, image_hash=image_sha256(record.image_path))
    person, context, _ = load_person_context(record)
    assert context.size == (12, 10) and person.size == (6, 8)


@pytest.mark.parametrize("tamper", ["path", "split_hash", "bbox", "source", "label", "hash", "identity"])
def test_manifest_hatasi_split_filtrelemeden_once_yakalanir(clean_data, tamper):
    root, manifest, rows = clean_data
    if tamper == "path":
        rows[-1]["image_path"] = "../outside.png"
    elif tamper == "split_hash":
        rows[-1]["image_hash"] = rows[0]["image_hash"]
    elif tamper == "bbox":
        rows[-1]["cleaned_bbox"] = [0, 0, 0, 1]
    elif tamper == "source":
        rows[-1]["source"] = "ade20k"
    elif tamper == "label":
        rows[-1]["label"] = "alexithymia"
    elif tamper == "hash":
        rows[-1]["image_hash"] = "bad"
    else:
        rows.append(rows[-1])
    rewrite(manifest, rows)
    with pytest.raises(DatasetFormatError):
        CleanManifestDataset(root, manifest, "train")  # Hata test splitte olsa da reddedilir.


def test_raw_parser_fallback_ve_bos_split_yok(clean_data):
    root, manifest, rows = clean_data
    with pytest.raises(DatasetFormatError, match="jsonl"):
        load_clean_manifest(root, manifest.with_suffix(".mat"))
    rewrite(manifest, [r for r in rows if r["split"] != "val"])
    with pytest.raises(DatasetNotReadyError):
        CleanManifestDataset(root, manifest, "val")


@pytest.mark.parametrize("error", ["missing", "corrupt", "changed_hash", "changed_size"])
def test_goruntu_hatasi_sessiz_atlanmaz(clean_data, error):
    root, manifest, _ = clean_data
    record = load_clean_manifest(root, manifest)[0]
    if error == "missing":
        record.image_path.unlink()  # Yalnız geçici fixture dosyası.
    elif error == "corrupt":
        record.image_path.write_bytes(b"not an image")
        record = replace(record, image_hash=image_sha256(record.image_path))
    elif error == "changed_hash":
        record = replace(record, image_hash="0" * 64)
    else:
        record = replace(record, image_size=(99, 99))
    with pytest.raises((DatasetNotReadyError, DatasetFormatError)):
        load_person_context(record)


@pytest.mark.parametrize("split", ["val", "test"])
def test_eval_deterministic(clean_data, split):
    root, manifest, _ = clean_data
    dataset = CleanManifestDataset(root, manifest, split)
    a, b = dataset[0], dataset[0]
    assert torch.equal(a["person"], b["person"]) and torch.equal(a["context"], b["context"])


def test_letterbox_context_kenarlarini_korur():
    image = Image.new("RGB", (224, 112), "white")
    image.putpixel((0, 0), (255, 0, 0))
    image.putpixel((223, 111), (0, 255, 0))
    transform = PersonContextTransform(training=False)
    _, context = transform(image, image)
    assert context[0, 56, 0] > context[1, 56, 0]
    assert context[1, 167, 223] > context[0, 167, 223]


def test_train_seed_ve_augmentasyon():
    image = Image.fromarray(np.arange(80 * 90 * 3, dtype=np.uint8).reshape(80, 90, 3))
    transform = PersonContextTransform(training=True)
    torch.manual_seed(12)
    a = transform(image, image)
    torch.manual_seed(12)
    b = transform(image, image)
    torch.manual_seed(13)
    c = transform(image, image)
    assert all(torch.equal(x, y) for x, y in zip(a, b))
    assert not torch.equal(a[0], c[0])


def test_train_shared_flip(monkeypatch):
    image = Image.fromarray(np.arange(12 * 10 * 3, dtype=np.uint8).reshape(10, 12, 3))
    transform = PersonContextTransform(training=True)
    transform.jitter = lambda image: image
    monkeypatch.setattr(torch, "rand", lambda *a: torch.tensor(0.0))
    person, context = transform(image, image)
    normal, _ = PersonContextTransform(training=False)(image, image)
    assert torch.equal(person, context) and torch.equal(person, normal.flip(-1))


@pytest.mark.parametrize("mode", ["person", "person_context"])
def test_yedi_logits_ve_frozen_bn_backward(mode):
    model = create_input_model(mode=mode).train()
    before = model.backbone.bn1.running_mean.clone()
    x = torch.randn(2, 3, 224, 224)
    output = model(x, x)
    assert output.shape == (2, 7)
    output.sum().backward()
    assert model.head.weight.grad is not None and model.backbone.conv1.weight.grad is None
    assert torch.equal(before, model.backbone.bn1.running_mean)
    assert model.head.training and not model.backbone.training
    model.eval()
    assert not model.head.training


def test_shared_backbone_interface_ve_unfreeze():
    model = make_model(TrainingConfig(model_mode="person_context", freeze_backbone=False))
    assert model.head.in_features == 1024
    assert all(p.requires_grad for p in model.parameters())
    assert model.backbone.bn1.training
    with pytest.raises(ValueError, match="context"):
        model(torch.zeros(2, 3, 224, 224))
    with pytest.raises(ValueError):
        create_input_model(mode="bad")


def test_config_pretrained_aktarimi_indirme_yapmadan(monkeypatch):
    from ani_kureleri_ml import input_model
    from torchvision.models import ResNet18_Weights
    original, calls = input_model.resnet18, []
    def fake_resnet(*, weights):
        calls.append(weights)
        return original(weights=None)
    monkeypatch.setattr(input_model, "resnet18", fake_resnet)
    model = make_model(TrainingConfig(pretrained=True, model_mode="person_context"))
    assert model.mode == "person_context"
    assert calls == [ResNet18_Weights.IMAGENET1K_V1]


@pytest.mark.parametrize("weighting", ["none", "inverse", "inverse_sqrt", "effective_number"])
def test_loss_weight_config(weighting):
    counts = dict(zip(EMOTION_CLASSES, [147, 99, 5311, 109, 337, 255, 108]))
    loss = make_loss(TrainingConfig(class_weighting=weighting), counts)
    if weighting == "none":
        assert loss.weight is None
    else:
        assert loss.weight.shape == (7,) and loss.weight.mean() == pytest.approx(1)
        if weighting == "inverse_sqrt":
            assert loss.weight.tolist() == pytest.approx([1.141442, 1.390897, 0.189900, 1.325560, 0.753872, 0.866647, 1.331682], abs=1e-6)


def test_seed_everything_ve_worker():
    seed_everything(123)
    first = (random.random(), np.random.rand(), torch.rand(1))
    seed_everything(123)
    second = (random.random(), np.random.rand(), torch.rand(1))
    assert first[:2] == second[:2] and torch.equal(first[2], second[2])
    seed_worker(0)
    value = (random.random(), np.random.rand())
    seed_worker(0)
    assert value == (random.random(), np.random.rand())


def test_loaders_shuffle_ve_split_izolasyonu(clean_data):
    root, manifest, _ = clean_data
    config = TrainingConfig(batch_size=3)
    loaders = make_loaders(root, manifest, config)
    assert isinstance(loaders["train"].sampler, RandomSampler)
    assert all(isinstance(loaders[s].sampler, SequentialSampler) for s in ("val", "test"))
    for split, loader in loaders.items():
        # Küçük fixture'daki bütün batch'ler; gerçek epoch training değildir.
        assert {s for batch in loader for s in batch["split"]} == {split}
    one = [loaders["train"].dataset.records[i].sample_id for i in make_loaders(root, manifest, config)["train"].sampler]
    two = [loaders["train"].dataset.records[i].sample_id for i in make_loaders(root, manifest, config)["train"].sampler]
    assert one == two


def test_macro_f1_precision_recall_matrix():
    labels = torch.arange(7).repeat_interleave(2)
    predictions = labels.clone()
    predictions[1] = 1
    result = classification_metrics(labels, predictions)
    assert result["accuracy"] == pytest.approx(13 / 14)
    assert result["macro_f1"] == pytest.approx((2 / 3 + 0.8 + 5) / 7)
    assert result["balanced_accuracy"] == pytest.approx(6.5 / 7)
    assert result["per_class"]["anger"]["recall"] == 0.5
    assert result["confusion_matrix"][0][1] == 1


def test_majority_baseline_helper_referans():
    train = dict(zip(EMOTION_CLASSES, [147, 99, 5311, 109, 337, 255, 108]))
    test = dict(zip(EMOTION_CLASSES, [82, 40, 3074, 85, 239, 154, 97]))
    result = majority_baseline(train, test)
    labels = [i for i, c in enumerate(EMOTION_CLASSES) for _ in range(test[c])]
    metrics = classification_metrics(labels, [2] * len(labels))
    for key in ("accuracy", "macro_f1", "balanced_accuracy"):
        assert metrics[key] == pytest.approx(result[key])
        assert result[key] == pytest.approx(A20_MAJORITY_BASELINE[key])


@pytest.mark.parametrize("labels,predictions", [([], []), ([7], [0]), ([0], [7]), ([0.5], [0]), ([0], [0, 1])])
def test_metric_gecersiz_girdi(labels, predictions):
    with pytest.raises(ValueError):
        classification_metrics(labels, predictions)


@pytest.mark.parametrize("change", [{"batch_size": 0}, {"class_weighting": "bad"}, {"model_mode": "bad"},
    {"image_size": 128}, {"selection_metric": "accuracy"}, {"learning_rate": float("nan")}, {"seed": -1}])
def test_config_gecersiz_ayar(change):
    with pytest.raises(ValueError):
        TrainingConfig(**change)


def test_fixture_smoke_optimizer_ve_checkpoint_yok(clean_data, monkeypatch):
    root, manifest, _ = clean_data
    def forbidden(*args, **kwargs):
        pytest.fail("A21 optimizer/checkpoint çalıştırdı.")
    monkeypatch.setattr(torch.optim, "Adam", forbidden)
    monkeypatch.setattr(torch.optim, "SGD", forbidden)
    monkeypatch.setattr(torch, "save", forbidden)
    result = run_smoke(root, manifest, TrainingConfig())
    assert result["optimizer_steps"] == result["checkpoints_written"] == 0
    assert not result["training_started"]
    for mode in ("person", "person_context"):
        assert result["models"][mode]["output_shape"] == [2, 7]
    with pytest.raises(ValueError, match="pretrained"):
        run_smoke(root, manifest, TrainingConfig(pretrained=True))
