import hashlib
from io import BytesIO
import json
import sqlite3
from zipfile import ZipFile

from PIL import Image, ImageDraw
import pytest

from ani_kureleri_ml import emoset_prepare as prepare
from ani_kureleri_ml import photo_analysis
from ani_kureleri_ml.face_prepare import sha
from ani_kureleri_ml.photo_analysis import PersonBox


def sample_jpeg(index):
    im = Image.new("RGB", (40, 40), (index * 11, index * 8, index * 3))
    draw = ImageDraw.Draw(im)
    draw.ellipse((2 + index, 2, 15 + index, 14 + index), fill="white")
    output = BytesIO()
    im.save(output, "JPEG")
    return output.getvalue()


def make_archive(path):
    with ZipFile(path, "w") as archive:
        prefix = "EmoSet-118K/"
        rows = {"train": [], "val": []}
        for index, label in enumerate(prepare.SCENE_CLASSES):
            name = f"{label}_fixture"
            img = f"image/{label}/{name}.jpg"
            anno = f"annotation/{label}/{name}.json"
            rows["train"].append([label, img, anno])
            archive.writestr(prefix + img, sample_jpeg(index))
            archive.writestr(prefix + anno, json.dumps({"emotion": label}))
        rows["val"] = [
            ["awe", "awe_missing", "image/awe/awe_missing.jpg", "annotation/awe/awe_missing.json"],
            ["anger", "anger_corrupt", "image/anger/anger_corrupt.jpg", "annotation/anger/anger_corrupt.json"],
        ]
        archive.writestr(prefix + rows["val"][1][2], b"bad image")
        archive.writestr(prefix + rows["val"][1][3], '{"emotion":"anger"}')
        for split, members in rows.items():
            archive.writestr(prefix + f"{split}.json", json.dumps(members))
        archive.writestr(prefix+"info.json", json.dumps(
            {"label2idx":{label:i for i,label in enumerate(prepare.SCENE_CLASSES)}}))
        # Accessing the test split would fail the integration fixture.
        archive.writestr(prefix+"test.json", "not json")


def test_archive_audit_and_pilot_resume_without_test_split(tmp_path, monkeypatch):
    path = tmp_path/"mock.zip"
    output = tmp_path/"result"
    output.mkdir()
    pause = output/"PAUSE"
    pause.touch()
    make_archive(path)
    before = sha(path)
    model = tmp_path/"fake.onnx"
    model.write_bytes(b"model")
    calls = []

    class Detector:
        def __init__(self, path):
            pass

        def detect(self, image):
            calls.append(image.size)
            return [PersonBox((4, 4, 20, 20), .9)] if len(calls) % 2 else []

    monkeypatch.setattr(prepare, "EXPECTED_COUNTS", {"train":8,"val":2})
    monkeypatch.setattr(prepare, "PILOT_PER_CLASS", 1)
    monkeypatch.setattr(prepare, "peak_ram", lambda:123)
    monkeypatch.setattr(photo_analysis, "NanoDetPeople", Detector)
    prepare.run(path, output, model)
    assert not (output/"integrity.json").exists()
    pause.unlink()
    prepare.run(path, output, model)
    report = json.loads((output/"integrity.json").read_text())
    assert report["issues"] == {"train":{}, "val":{"missing_annotation":1,"missing_image":1,"unreadable_image":1}}
    assert report["test_split_opened"] is False
    assert sha(path) == before and len(calls) == 8
    rows = [json.loads(row) for row in (output/"clean_manifest.jsonl").read_text().splitlines()]
    assert {x["scene_label"]:x["app_emotion"] for x in rows} == {
        label:prepare.APP_MAPPING.get(label) for label in prepare.SCENE_CLASSES}
    pilot = json.loads((output/"pilot.json").read_text())
    assert sum(x["person_detected"] for x in pilot["classes"].values()) == 4
    assert (output/"pilot_qc.jpg").is_file()
    completed = prepare.run(path, output, model)
    report_path = tmp_path/"report.md"
    report_path.write_text("header\n<!-- full-audit-start -->\npending\n<!-- full-audit-end -->\nfooter")
    prepare.write_completion_report(report_path, *completed)
    rendered = report_path.read_text(encoding="utf-8")
    assert "Tam arşiv sonuçları" in rendered and "pending" not in rendered
    assert rendered.startswith("header\n") and rendered.endswith("\nfooter")
    assert len(calls) == 8
    with ZipFile(path) as archive, pytest.raises(ValueError, match="Only"):
        list(prepare.read_split(archive, prepare.package_prefix(archive), "test"))


def test_near_hash_group_requires_distance_and_shape():
    rows = [
        ("train", 2, "0000000000000007", 100, 100),
        ("train", 3, "0000000000000007", 100, 200),
        ("train", 4, "000000000000000f", 100, 100),
        ("val", 5, "0000000000000000", 200, 200),
    ]
    assert list(prepare.near_cross_split(rows)) == [(2,5,3)]


def test_clean_manifest_keeps_validation_copy_and_excludes_train(tmp_path):
    path = tmp_path/"fixture.zip"
    duplicate = sample_jpeg(0)
    with ZipFile(path,"w") as archive:
        for identity in ("train_duplicate","val_original"):
            archive.writestr(f"image/anger/{identity}.jpg",duplicate)
            archive.writestr(f"annotation/anger/{identity}.json",'{"emotion":"anger"}')
    rows = [
        prepare.Record(split,0,"anger",identity,f"image/anger/{identity}.jpg",f"annotation/anger/{identity}.json")
        for split,identity in (("train","train_duplicate"),("val","val_original"))
    ]
    with ZipFile(path) as archive, sqlite3.connect(":memory:") as db:
        assert prepare.scan(archive,"",rows,db,tmp_path)
        clean,groups,near,dropped = prepare.make_manifest(db,tmp_path)
    assert groups["image_sha"]["cross_split_groups"] == 1
    assert clean["train"] == {} and clean["val"] == {"anger":1}
    assert near == 0 and dropped == {("train","duplicate_image_sha"):1}
