from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace

from PIL import Image
import pytest

from ani_kureleri_ml.emotion_decision import DecisionConfig, Thresholds, decide, feedback
from ani_kureleri_ml.emotions import EMOTION_CLASSES
from ani_kureleri_ml.photo_analysis import PersonBox
from ani_kureleri_ml.photo_people import PhotoFace
from ani_kureleri_ml.scene_emotions import SCENE_CLASSES
from ani_kureleri_ml.unified_photo import analyze_photo


def prediction(version, labels, leading):
    remainder = (1 - sum(leading.values())) / (len(labels) - len(leading))
    scores = {label: leading.get(label, remainder) for label in labels}
    label = max(scores, key=scores.get)
    return {"model_version": version, "emotion": label, "confidence": scores[label],
            "probabilities": scores}


def photo():
    stream = BytesIO()
    Image.new("RGB", (70, 40)).save(stream, "PNG")
    return stream.getvalue()


@pytest.mark.parametrize("count,with_face,aligned,versions,statuses", [
    (0, False, False, ["A31.3"], []),
    (1, True, True, ["A30.4"], ["accepted"]),
    (1, False, False, ["A22"], ["no_face"]),
    (1, True, False, ["A22"], ["alignment_failed"]),
    (2, True, True, ["A30.4", "A30.4", "A31.3"], ["accepted", "accepted"]),
])
def test_routing_preserves_targets(count, with_face, aligned, versions, statuses):
    boxes = [PersonBox((i * 34, 0, i * 34 + 33, 40), .9) for i in range(count)]

    def observe(_, box):
        x = box[0]
        face = PhotoFace((x+10, 4, x+24, 24),
                         ((x+12, 8), (x+20, 8), (x+16, 12), (x+12, 18), (x+20, 18)), .9)
        return [face] if with_face else []

    aligner = SimpleNamespace(observe=observe,
                              align_face=lambda *_: Image.new("RGB", (224, 224)) if aligned else None)
    called = []

    def infer(version, labels):
        def run(image):
            called.append(version)
            assert image.size == {"A31.3": (70, 40), "A22": (33, 40), "A30.4": (224, 224)}[version]
            return prediction(version, labels, {"fear": .72})
        return run

    result = analyze_photo(photo(), SimpleNamespace(detect=lambda _: boxes), aligner,
                           infer("A22", EMOTION_CLASSES), infer("A30.4", EMOTION_CLASSES),
                           infer("A31.3", SCENE_CLASSES))
    assert called == versions
    assert result["person_count"] == count
    assert result["face_count"] == (count if with_face else 0)
    assert result["aligned_face_count"] == (count if aligned else 0)
    assert result["target_selection_required"] is (count > 1)
    assert result["person_detection"] == ("detected" if count else "none_detected")
    people = [target for target in result["targets"] if "person_id" in target]
    assert [person["face_status"] for person in people] == statuses
    assert [target["prediction"]["fallback_used"] for target in result["targets"]] == [
        version == "A22" for version in versions]


@pytest.mark.parametrize("leading,reasons,manual,n_suggestions", [
    ({"fear": .65}, [], False, 1),
    ({"fear": .52, "anger": .15}, ["low_score"], False, 1),
    ({"fear": .45, "anger": .35}, ["low_score", "close_top_two"], False, 2),
    ({"fear": .36, "anger": .30, "joy": .28}, ["low_score", "three_or_more_close"], True, 2),
])
def test_uncertainty_and_user_control(leading, reasons, manual, n_suggestions):
    result = decide(prediction("A22", EMOTION_CLASSES, leading), "person")["decision"]
    assert result["reasons"] == reasons
    assert result["uncertain"] is bool(reasons)
    assert result["highlight_manual_choice"] is manual
    assert result["user_confirmation_required"]
    assert len(result["suggestions"]) == n_suggestions
    assert result["manual_options"][-1] == {"emotion": "alexithymia", "label": "Duygumu belirleyemiyorum"}


def test_unmapped_scene_feedback_never_changes_original():
    original = prediction("A31.3", SCENE_CLASSES, {"awe": .8})
    result = decide(original, "scene", config=DecisionConfig(scene=Thresholds(.85, .04)))
    assert result["decision"]["reasons"] == ["low_score", "unmapped_scene_label"]
    assert result["decision"]["highlight_manual_choice"]
    assert result["decision"]["suggestions"] == [
        {"source_label": "awe", "source_score": .8, "app_emotion": "surprise", "mapping": "semantic_suggestion"}]
    assert result["direct_app_emotion"] is None
    assert result["original_scores"] == original["probabilities"]
    assert "surprise" not in result["original_scores"] and "alexithymia" not in result["original_scores"]
    analysis = {"analysis_id": "fixture", "targets": [{"target_id": "scene", "prediction": result}]}
    before = deepcopy(analysis)
    record = feedback(analysis, "scene", "alexithymia")
    assert record["user_selected_emotion"] == record["final_emotion"] == "alexithymia"
    assert record["sphere_color"] == "#808080"
    assert record["prediction"]["original_emotion"] == "awe"
    record["prediction"]["original_scores"]["awe"] = 0
    assert analysis == before
    with pytest.raises(ValueError, match="target"):
        feedback(analysis, "person:1", "anger")
