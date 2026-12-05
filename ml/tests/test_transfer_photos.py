from io import BytesIO
from types import SimpleNamespace

from PIL import Image
import pytest

from ani_kureleri_ml.compare_transfer_photos import compare_photo, expected_labels
from ani_kureleri_ml.photo_analysis import PersonBox
from ani_kureleri_ml.photo_people import PhotoFace, associate_faces


def photo():
    buffer = BytesIO()
    Image.new("RGB", (60, 32)).save(buffer, "PNG")
    return buffer.getvalue()


def face_at(x, y):
    return PhotoFace((x-8, y-9, x+8, y+9),
                     ((x-4, y-4), (x+4, y-4), (x, y), (x-3, y+5), (x+3, y+5)), .95)


def test_compare_uses_a22_for_unalignable_face():
    detector = SimpleNamespace(detect=lambda _: [
        PersonBox((0, 0, 28, 32), .9), PersonBox((30, 0, 60, 32), .9)])
    calls = []
    aligned = Image.new("RGB", (224, 224))

    def observe(crop, target):
        calls.append(target)
        return [face_at(target[0]+14, 15)]

    baseline = {"emotion": "sadness", "confidence": .5}
    candidate = {"emotion": "fear", "confidence": .6}

    def infer(face):
        assert face is aligned
        return candidate

    aligner = SimpleNamespace(observe=observe, align_face=lambda crop, target, face:
                              aligned if target[0] == 0 else None)
    result = compare_photo(photo(), detector, aligner,
                           SimpleNamespace(predict_rgb_crop=lambda _: baseline),
                           SimpleNamespace(predict=infer), {1: "fear", 2: "sadness", 3: "joy"})
    assert calls == [(0, 0, 28, 32), (30, 0, 60, 32)]
    assert result["status"] == "multiple_people"
    assert (result["person_count"], result["face_count"], result["aligned_face_count"]) == (2, 2, 1)
    first, second = result["people"]
    assert first["a22"] == baseline and first["selected_prediction"] == candidate
    assert first["label_changed"] and not first["fallback_used"]
    assert second["a30_4"] is None and second["fallback_used"]
    assert second["face_status"] == "alignment_failed"
    assert second["label_changed"] is None and second["selected_prediction"] == baseline
    assert first["expected"]["a30_4_match"] and not first["expected"]["a22_match"]
    assert second["expected"]["selected_match"] and second["expected"]["a30_4_match"] is None
    assert result["unmatched_expected"] == [{"person_id": 3, "emotion": "joy"}]


def test_compare_skips_all_inference_for_no_people():
    detector = SimpleNamespace(detect=lambda _: [])
    result = compare_photo(photo(), detector, None, None, None)
    assert result["status"] == "no_person" and result["people"] == []


@pytest.mark.parametrize("boxes,face", [
    (((0, 0, 80, 100), (22, 0, 102, 100)), face_at(40, 26)),  # selfie
    (((0, 0, 90, 115), (12, 11, 88, 107)), face_at(48, 34)),  # raised arm expands one silhouette
    (((0, 0, 99, 99), (20, 0, 118, 80)), face_at(45, 18)),  # close-up
])
def test_shared_face_and_mutual_body_overlap_remove_only_lower_score_box(boxes, face):
    kept, removed, ownership, _ = associate_faces(
        [PersonBox(boxes[0], .80), PersonBox(boxes[1], .91)], [[face], [face]])
    assert kept == [1] and removed == {0: 1}
    assert ownership == {1: ("accepted", face)}


def test_close_group_preserves_different_people_and_face_ownership():
    first, second = face_at(17, 26), face_at(86, 25)
    boxes = [PersonBox((0, 0, 82, 100), .8), PersonBox((22, 0, 104, 100), .9)]
    kept, removed, ownership, _ = associate_faces(boxes, [[first], [second]])
    assert kept == [0, 1] and removed == {}
    assert ownership == {0: ("accepted", first), 1: ("accepted", second)}


def test_fully_contained_small_box_does_not_merge_with_large_person_box():
    face = face_at(50, 31)
    boxes = [PersonBox((0, 0, 120, 180), .8), PersonBox((31, 6, 67, 62), .9)]
    kept, removed, ownership, _ = associate_faces(boxes, [[face], [face]])
    assert kept == [0, 1] and removed == {}
    assert ownership == {0: ("ambiguous_owner", None), 1: ("ambiguous_owner", None)}


def test_one_visible_face_never_merges_boxes_without_matching_independent_observations():
    face = face_at(40, 26)
    boxes = [PersonBox((0, 0, 82, 100), .8), PersonBox((22, 0, 104, 100), .9)]
    kept, removed, ownership, _ = associate_faces(boxes, [[face], []])
    assert kept == [0, 1] and removed == {}
    assert ownership == {0: ("ambiguous_owner", None), 1: ("ambiguous_owner", None)}


def test_neighbor_with_face_center_but_clipped_landmarks_does_not_veto_owner():
    face = face_at(51, 83)
    boxes = [PersonBox((0, 0, 80, 85), .8), PersonBox((20, 30, 95, 125), .9)]
    kept, removed, ownership, _ = associate_faces(boxes, [[face], [face]])
    assert kept == [0, 1] and removed == {}
    assert ownership == {0: ("ambiguous_owner", None), 1: ("accepted", face)}


def test_expected_csv_supports_bom_relative_paths_and_rejects_duplicates(tmp_path):
    path = tmp_path / "labels.csv"
    path.write_text("file,person_id,emotion\nFolder\\Photo.JPG,1,JOY\n", encoding="utf-8-sig")
    assert expected_labels(path) == {"folder/photo.jpg": {1: "joy"}}
    with path.open("a", encoding="utf-8") as stream:
        stream.write("folder/photo.jpg,1,anger\n")
    with pytest.raises(ValueError, match="duplicate"):
        expected_labels(path)
