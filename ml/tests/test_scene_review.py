from io import BytesIO
import hashlib
import json
import sqlite3
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from PIL import Image

from ani_kureleri_ml import scene_review


def test_groups_preserves_split_and_rejects_test(tmp_path):
    path = tmp_path/"source.jsonl"
    rows = [{"split":"train","scene_label":"fear","sample_id":identity} for identity in ("z","b","a")]
    rows.append({"split":"val","scene_label":"fear","sample_id":"v"})
    path.write_text("".join(json.dumps(row)+"\n" for row in rows),encoding="utf-8")
    first = scene_review.groups(path)
    path.write_text("".join(json.dumps(row)+"\n" for row in reversed(rows)),encoding="utf-8")
    assert scene_review.groups(path) == first
    assert len(first["train","fear"]) == 3 and len(first["val","fear"]) == 1
    with path.open("a",encoding="utf-8") as stream:
        stream.write('{"split":"test","scene_label":"fear","sample_id":"t"}\n')
    with pytest.raises(ValueError,match="Unexpected split"):
        scene_review.groups(path)


def test_explicit_review_controls_manifest_and_revocation(tmp_path, monkeypatch):
    monkeypatch.setattr(scene_review,"QUOTA",{"train":1,"val":1})
    candidates = [{"split":split,"scene_label":label,"review_id":f"{split}-{label}",
                   "person_boxes":0,"metadata_hint":False}
                  for split in scene_review.SPLITS for label in scene_review.SCENE_CLASSES]
    with ZipFile(tmp_path/"archive.zip","w") as archive:
        review = scene_review.Review(tmp_path,{"source":{},"candidates":candidates},archive)
        manifest = tmp_path/"scene_pilot_manifest.json"
        assert review.manifest()[2] is False and not manifest.exists()
        decisions = {row["review_id"]:"accept" for row in candidates}
        decisions["val-fear"]="uncertain"
        review.decisions.write_text(json.dumps(decisions))
        assert review.manifest()[2] is False
        decisions["val-fear"]="accept"
        review.decisions.write_text(json.dumps(decisions))
        assert review.manifest()[2] is True
        chosen = json.loads(manifest.read_text())
        assert chosen["scene_classes"] == list(scene_review.SCENE_CLASSES)
        assert len(chosen["samples"]) == 16 and all(i["human_review"]=="accepted" for i in chosen["samples"])
        del decisions["train-anger"]
        review.decisions.write_text(json.dumps(decisions))
        assert review.manifest()[2] is False and not manifest.exists()


def test_local_review_saves_explicit_decision(tmp_path):
    row = {"split":"train","scene_label":scene_review.SCENE_CLASSES[0],"review_id":"train-one"}
    with ZipFile(tmp_path/"archive.zip","w") as archive:
        review = scene_review.Review(tmp_path,{"source":{},"candidates":[row]},archive)
        handler = object.__new__(review.handler())
        handler.server = SimpleNamespace(server_port=8765)
        handler.path = "/decision"
        errors, replies = [], []
        handler.send_error = errors.append
        handler.send = lambda body, _: replies.append(json.loads(body))
        handler.headers = {}
        handler.do_POST()
        assert errors == [403] and not review.decisions.exists()
        body = b"id=train-one&decision=accept"
        handler.headers = {"Origin":"http://127.0.0.1:8765","X-Review-Token":review.token,
                           "Content-Length":str(len(body))}
        handler.rfile = BytesIO(body)
        handler.do_POST()
        assert replies[0]["counts"]["train"][row["scene_label"]] == 1
        assert json.loads(review.decisions.read_text()) == {"train-one":"accept"}


def test_supplement_preserves_saved_decisions_and_order(tmp_path):
    (tmp_path / "thumbs").mkdir()
    archive_path = tmp_path / "archive.zip"
    original = {"review_id": "train-excitement-0001", "split": "train",
                "scene_label": "excitement", "image_sha256": "original"}
    image = BytesIO()
    Image.new("RGB", (8, 8)).save(image, format="JPEG")
    jpeg = image.getvalue()
    reserve = {**original, "review_id": "train-excitement-0002", "image_member": "reserve.jpg",
               "image_sha256": hashlib.sha256(jpeg).hexdigest(),
               "person_boxes": 0, "metadata_hint": False}
    with ZipFile(archive_path, "w") as archive:
        archive.writestr("reserve.jpg", jpeg)
    target = tmp_path / "candidates.json"
    target.write_text(json.dumps({
        "source": {"archive_sha256": scene_review.sha(archive_path)},
        "candidates": [original],
        "counts": {"train": {"excitement": 1}},
    }), encoding="utf-8")
    decisions = tmp_path / "decisions.json"
    saved = b'{"train-excitement-0001":"reject"}\n'
    decisions.write_bytes(saved)
    db = sqlite3.connect(tmp_path / "candidates.sqlite")
    with db:
        db.execute("CREATE TABLE candidate(split TEXT,label TEXT,rank INTEGER,priority INTEGER,data TEXT)")
        db.execute("INSERT INTO candidate VALUES (?, ?, ?, ?, ?)",
                   ("train", "excitement", 2, 0, json.dumps(reserve)))
    db.close()

    scene_review.supplement(archive_path, tmp_path)
    scene_review.supplement(archive_path, tmp_path)

    assert decisions.read_bytes() == saved
    result = json.loads(target.read_text(encoding="utf-8"))
    assert result["candidates"] == [original, reserve]
    assert result["counts"]["train"]["excitement"] == 2
    assert (tmp_path / "thumbs" / "train-excitement-0002.jpg").exists()
