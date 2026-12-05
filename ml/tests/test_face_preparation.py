from types import SimpleNamespace
import sqlite3

import numpy as np
import pytest

from ani_kureleri_ml.emotions import EMOTION_CLASSES
from ani_kureleri_ml.face_prepare import config_guard, pilot_records, select_face
from ani_kureleri_ml.face_control import LibreFaceEncoder, digest, verify_feature


def detection(x=0):
    return np.array([20+x, 20, 30, 30, 25+x, 25, 45+x, 25, 35+x, 35,
                     28+x, 43, 42+x, 43, .95])


def test_face_ownership_ambiguous_when_multiple_or_competing():
    target=(0,0,100,100)
    good=detection()
    assert select_face([good],target,[])[0]=="accepted"
    assert select_face([good,detection(35)],target,[])[0]=="ambiguous_owner"
    assert select_face([good],target,[(30,30,70,70)])[0]=="ambiguous_owner"
    assert select_face([detection(110)],target,[])[0]=="no_face"


def test_class_balanced_train_pilot_repeatable():
    rows=[SimpleNamespace(split=split,label=label,sample_id=f"{split}:{label}:{i}")
          for split in ("train","val","test") for label in EMOTION_CLASSES for i in range(6)]
    chosen=pilot_records(rows)
    assert chosen==pilot_records(rows) and len(chosen)==28
    for label in EMOTION_CLASSES:
        assert sum(row.label==label and row.split=="train" for row in chosen)==4


def test_provenance_rejects_changed_config():
    with sqlite3.connect(":memory:") as db:
        config_guard(db,{"weights":"a","resize":224})
        config_guard(db,{"resize":224,"weights":"a"})
        with pytest.raises(ValueError,match="provenance"):
            config_guard(db,{"resize":256,"weights":"a"})


def test_feature_checksum_and_numeric_integrity():
    blob=np.zeros(512,dtype="<f4").tobytes()
    assert verify_feature(blob,digest(blob)).shape==(512,)
    with pytest.raises(ValueError,match="corrupted"):
        verify_feature(blob,"changed")
    bad=np.full(512,np.nan,dtype="<f4").tobytes()
    with pytest.raises(ValueError,match="Nonfinite"):
        verify_feature(bad,digest(bad))


def test_libreface_denied_before_loading_artifact(tmp_path):
    with pytest.raises(PermissionError):
        LibreFaceEncoder(tmp_path/"weight.nupkg",None)
