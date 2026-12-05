from copy import deepcopy
import json
import math

from PIL import Image
import pytest
from scipy.io import savemat

from ani_kureleri_ml.clean_manifest import audit_clean_manifest, build_clean_manifest
from ani_kureleri_ml.data_quality import (classify_bbox, clean_rows, duplicate_analysis,
                                         majority_baseline, weighting_candidates)
from ani_kureleri_ml.dataset import DatasetFormatError
from ani_kureleri_ml.dataset_audit import image_sha256
from ani_kureleri_ml.emotions import EMOTION_CLASSES, EMOTIC_TO_PROJECT_CLASS


def row(split, bbox=(0, 0, 8, 8), label="joy", path="emotic/mscoco/a.png"):
    quality = classify_bbox(bbox, (8, 8))
    return {"split": split, "image_hash": "a" * 64, "image_path": path,
            "original_bbox": quality.original, "cleaned_bbox": quality.cleaned,
            "targets": (label,), "sample_id": split + str(bbox)}


@pytest.mark.parametrize("splits,winner", [(("train", "test"), "test"), (("train", "val"), "val"),
    (("val", "test"), "test"), (("train", "val", "test"), "test")])
def test_hash_priority_tum_lower_split_kisilerini_cikarir(splits, winner):
    rows = [row(s, bbox=b) for s in splits for b in ((0, 0, 4, 8), (4, 0, 8, 8))]
    before = deepcopy(rows)
    cleaned, excluded = clean_rows(rows)
    assert len(cleaned) == 2 and {r["split"] for r in cleaned} == {winner}
    assert excluded["lower_priority_split"] == len(rows) - 2
    assert rows == before


def test_ust_split_etiketi_uygunsuzken_de_hash_rezerve_edilir():
    test = row("test") | {"targets": ()}
    assert clean_rows([row("train"), test])[0] == []


def test_farkli_path_ayni_byte_hash_ayni_sonuc():
    cleaned, _ = clean_rows([row("train"), row("test", path="emotic/ade20k/copy.png")])
    assert len(cleaned) == 1 and cleaned[0]["split"] == "test"


@pytest.mark.parametrize("bbox,reason,recoverable", [
    ((0, 0, 9, 8), "out_of_bounds_only", True),
    ((-1, 0, 8, 8), "negative_coordinate", True),
    ((1, 0, 1, 8), "zero_width", False),
    ((0, 1, 8, 1), "zero_height", False),
    ((4, 0, 1, 8), "reversed_x", False),
    ((0, 4, 8, 1), "reversed_y", False),
    ((0, 0, math.inf, 8), "non_finite", False),
    ((9, 0, 10, 8), "no_image_intersection", False),
    ((0, 0, 8), "other", False),
])
def test_bbox_kategorileri(bbox, reason, recoverable):
    quality = classify_bbox(bbox, (8, 8))
    assert reason in quality.reasons and quality.recoverable == recoverable
    if not recoverable:
        assert quality.cleaned is None


def test_clip_orijinal_metadata_korunur():
    original = [-2, -3, 10, 12]
    quality = classify_bbox(original, (8, 8))
    assert quality.original == (-2, -3, 10, 12)
    assert quality.cleaned == (0, 0, 8, 8)
    assert original == [-2, -3, 10, 12]
    clean, _ = clean_rows([row("train", tuple(original))])
    assert clean[0]["original_bbox"] == tuple(original)
    assert clean[0]["bbox"] == quality.cleaned


def test_intersection_yok_veya_zero_area_clip_kurtarmaz():
    assert classify_bbox((-3, 0, 0, 8), (8, 8)).cleaned is None
    assert classify_bbox((0, 8, 8, 10), (8, 8)).cleaned is None


def test_duplicate_grup_sayimlari_kisi_sayisi_degil():
    rows = [row("train"), row("test"), row("test", (1, 1, 8, 8), "fear")]
    summary, groups = duplicate_analysis(rows)
    assert summary["cross_split_groups"] == 1
    assert summary["counts"]["train-test"] == 1
    for flag in ("same_bbox", "different_bbox", "same_label", "different_label", "same_path"):
        assert summary["counts"][flag] == 1
    assert len(groups[0]["people"]) == 3


def test_weight_formulleri_ve_normalizasyon():
    counts = {c: i + 1 for i, c in enumerate(EMOTION_CLASSES)}
    weights = weighting_candidates(counts, beta=0.9)
    for values in weights.values():
        assert sum(values.values()) / 7 == pytest.approx(1)
        assert values["anger"] > values["fear"]
    assert weights["inverse"]["anger"] / weights["inverse"]["fear"] == pytest.approx(7)
    assert weights["inverse_sqrt"]["anger"] / weights["inverse_sqrt"]["fear"] == pytest.approx(math.sqrt(7))
    assert weights["effective_number"]["anger"] / weights["effective_number"]["fear"] == pytest.approx((1 - 0.9**7) / (1 - 0.9))
    with pytest.raises(DatasetFormatError):
        weighting_candidates(counts | {"fear": 0})


def test_majority_train_secimi_ve_analitik_metrikler():
    train = dict.fromkeys(EMOTION_CLASSES, 1) | {"anger": 10}
    test = dict.fromkeys(EMOTION_CLASSES, 1) | {"joy": 14}
    baseline = majority_baseline(train, test)
    assert baseline["predicted_class"] == "anger"  # Test çoğunluğu sınıf seçimine sızmaz.
    assert baseline["accuracy"] == pytest.approx(1 / 20)
    assert baseline["macro_f1"] == pytest.approx((2 / 21) / 7)
    assert baseline["balanced_accuracy"] == pytest.approx(1 / 7)


def fixture_dataset(root):
    for source in ("ade20k", "emodb_small", "framesdb", "mscoco"):
        (root / "emotic" / source).mkdir(parents=True)
    (root / "Annotations").mkdir()
    raw = {}
    for s, split in enumerate(("train", "val", "test")):
        records = []
        for c, category in enumerate(EMOTIC_TO_PROJECT_CLASS):
            name = f"{split}-{c}.png"
            Image.new("RGB", (8, 8), (c * 25, s * 70, 100)).save(root / "emotic" / "mscoco" / name)
            person = {"body_bbox": [-1, 0, 9, 8] if split == "test" and c == 0 else [0, 0, 8, 8],
                      "annotations_categories": {"categories": [category]}}
            if split != "train":
                person["combined_categories"] = [category]
            records.append({"filename": name, "folder": "mscoco", "image_size": {"n_col": 8, "n_row": 8}, "person": person})
        raw[split] = records
    # Test görüntüsünü train'de farklı bbox ve duygu ile de etiketle.
    duplicate = deepcopy(raw["test"][0])
    duplicate["person"] = [{"body_bbox": [1, 1, 5, 5], "annotations_categories": {"categories": ["Fear"]}},
                           {"body_bbox": [2, 2, 7, 7], "annotations_categories": {"categories": ["Happiness"]}}]
    raw["train"].append(duplicate)
    savemat(root / "Annotations" / "Annotations.mat", raw)


def test_fixture_uc_tanima_ve_yazilmis_manifest_audit(tmp_path):
    root = tmp_path / "dataset"
    fixture_dataset(root)
    annotation = root / "Annotations" / "Annotations.mat"
    before = image_sha256(annotation)
    result = build_clean_manifest(root, tmp_path / "output", workers=2, progress=lambda m: None)
    assert result["clean_audit"]["accepted_total"] == 21
    assert result["clean_audit"]["cross_split_hash_groups"] == 0
    assert result["clean_audit"]["clipped_samples"] == 1
    assert result["excluded_by_priority_then_bbox_then_label"]["lower_priority_split"] == 2
    assert result["all_annotation_duplicates"]["counts"]["train-test"] == 1
    assert result["annotation_sha256_after"] == before
    assert image_sha256(annotation) == before
    assert all(v["total"] == 3 for v in result["clean_audit"]["classes"].values())
    assert result["training_started"] is False
    with pytest.raises(DatasetFormatError, match="mevcut"):
        build_clean_manifest(root, tmp_path / "output", progress=lambda m: None)


@pytest.mark.parametrize("tamper", ["hash", "bbox", "leakage", "path", "identity", "original", "label", "source"])
def test_manifest_audit_fail_closed(tmp_path, tamper):
    root = tmp_path / "dataset"
    fixture_dataset(root)
    output = tmp_path / "output"
    build_clean_manifest(root, output, workers=1, progress=lambda m: None)
    path = output / "emotic_clean_manifest.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    if tamper == "hash":
        rows[0]["image_hash"] = "0" * 64
    elif tamper == "bbox":
        rows[0]["bbox"] = [0, 0, 0, 8]
    elif tamper == "path":
        rows[0]["image_path"] = "../outside.png"
    elif tamper == "identity":
        rows.append(rows[0])
    elif tamper == "original":
        rows[0]["original_bbox"] = [1, 1, 2, 2]
    elif tamper == "label":
        rows[0]["label"] = "fear" if rows[0]["label"] != "fear" else "joy"
    elif tamper == "source":
        rows[0]["source"] = "ade20k"
    else:
        rows.append(rows[0] | {"split": "val", "sample_id": "extra", "bbox": [1, 1, 5, 5],
                               "cleaned_bbox": [1, 1, 5, 5], "original_bbox": [1, 1, 5, 5]})
    path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    with pytest.raises(DatasetFormatError):
        audit_clean_manifest(path, root, workers=1)


def test_dataset_icinde_cikti_yasak(tmp_path):
    with pytest.raises(DatasetFormatError, match="dataset"):
        build_clean_manifest(tmp_path, tmp_path / "output")
