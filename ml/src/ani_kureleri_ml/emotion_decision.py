"""Local decision and feedback contracts. Only the Python standard library is needed."""
from copy import deepcopy
from dataclasses import dataclass
import math

from .emotions import EMOTION_CLASSES
from .scene_emotions import APP_MAPPING, SCENE_CLASSES

APP_COLORS = dict(zip((*EMOTION_CLASSES, "alexithymia"),
                     ("#E53935", "#FB8C00", "#FDD835", "#43A047", "#1E88E5",
                      "#1A237E", "#8E24AA", "#808080"), strict=True))
MANUAL_OPTIONS = [{"emotion": emotion} for emotion in EMOTION_CLASSES] + [
    {"emotion": "alexithymia", "label": "Duygumu belirleyemiyorum"},
]
SCENE_SUGGESTIONS = {"amusement": "joy", "contentment": "joy", "excitement": "joy", "awe": "surprise"}


@dataclass(frozen=True)
class Thresholds:
    minimum_score: float = 0.60
    close_gap: float = 0.10

    def __post_init__(self):
        if not (0 <= self.minimum_score <= 1 and 0 <= self.close_gap <= 1):
            raise ValueError("Decision thresholds must be in [0, 1]")


@dataclass(frozen=True)
class DecisionConfig:
    person: Thresholds = Thresholds()
    scene: Thresholds = Thresholds()


def decide(prediction, analysis_type, *, fallback_used=False, config=DecisionConfig()):
    if analysis_type == "person":
        labels, thresholds = EMOTION_CLASSES, config.person
    elif analysis_type == "scene":
        labels, thresholds = SCENE_CLASSES, config.scene
    else:
        raise ValueError("Unknown analysis type")
    probabilities = prediction["probabilities"]
    if set(probabilities) != set(labels):
        raise ValueError("Unexpected original score vocabulary")
    scores = {label: float(probabilities[label]) for label in labels}
    if (any(not 0 <= score <= 1 for score in scores.values())
            or not math.isclose(sum(scores.values()), 1, rel_tol=0, abs_tol=1e-5)):
        raise ValueError("Invalid original score distribution")
    # Prefer the model's reported label when original scores are tied.
    top = sorted(labels, key=lambda label: (-scores[label], label != prediction["emotion"]))
    first, second = top[:2]
    if first != prediction["emotion"] or not math.isclose(scores[first], prediction["confidence"], abs_tol=1e-6):
        raise ValueError("Original prediction is inconsistent with its scores")
    gap = scores[first] - scores[second]
    close = [label for label in top if scores[first] - scores[label] <= thresholds.close_gap + 1e-12]
    direct = APP_MAPPING.get(first) if analysis_type == "scene" else first
    reasons = []
    if scores[first] < thresholds.minimum_score:
        reasons.append("low_score")
    if len(close) == 2:
        reasons.append("close_top_two")
    elif len(close) >= 3:
        reasons.append("three_or_more_close")
    if direct is None:
        reasons.append("unmapped_scene_label")
    suggestions = []
    for label in top[:2 if len(close) >= 2 else 1]:
        mapped = label if analysis_type == "person" else APP_MAPPING.get(label)
        suggestions.append({"source_label": label, "source_score": scores[label],
                            "app_emotion": mapped or SCENE_SUGGESTIONS.get(label),
                            "mapping": "direct" if mapped else "semantic_suggestion"})
    return {
        "analysis_type": analysis_type, "model_version": prediction["model_version"],
        "original_emotion": first, "original_scores": scores,
        "top_two": [{"emotion": label, "score": scores[label]} for label in (first, second)],
        "score_gap": gap, "direct_app_emotion": direct, "fallback_used": fallback_used,
        "decision": {"uncertain": bool(reasons), "reasons": reasons, "near_top": close,
                     "user_confirmation_required": True,
                     "highlight_manual_choice": len(close) >= 3 or direct is None,
                     "suggestions": suggestions, "manual_options": deepcopy(MANUAL_OPTIONS),
                     "thresholds": {"minimum_score": thresholds.minimum_score, "close_gap": thresholds.close_gap}},
    }


def feedback(analysis, target_id, user_emotion):
    if user_emotion not in APP_COLORS:
        raise ValueError("Select a supported application emotion")
    target = next((item for item in analysis["targets"] if item["target_id"] == target_id), None)
    if target is None:
        raise ValueError(f"Unknown analysis target: {target_id}")
    return {"schema_version": 1, "analysis_id": analysis["analysis_id"], "target_id": target_id,
            "prediction": deepcopy(target["prediction"]), "user_selected_emotion": user_emotion,
            "final_emotion": user_emotion, "sphere_color": APP_COLORS[user_emotion]}
