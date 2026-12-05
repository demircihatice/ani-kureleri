"""Fixed validation-only late fusion of cached A22 and EmotiEffLib predictions."""
import argparse
from pathlib import Path
from statistics import mean, stdev

import torch

from .emotieff_stability import METRICS, SEEDS, cached_inputs, summarize
from .emotieff_transfer import DIMENSION, paired_a22_scores, ranked_metrics
from .emotions import EMOTION_CLASSES
from .face_prepare import sha
from .train import load_checkpoint, write_json
from .transfer_stability import read_json


def reciprocal_rank_fusion(face, person):
    face_order = face.argsort(dim=1, descending=True, stable=True)
    person_order = person.argsort(dim=1, descending=True, stable=True)
    face_ranks = face_order.argsort(dim=1) + 1
    person_ranks = person_order.argsort(dim=1) + 1
    # Use exact integer scores for the sum of reciprocal ranks. A tie favors the
    # class ranked higher by the face model, without affecting unequal sums.
    scale = 420  # lcm(1, ..., 7)
    return (scale // face_ranks + scale // person_ranks) * len(EMOTION_CLASSES) - face_ranks


def calibration(labels, probabilities):
    n = len(labels)
    actual = probabilities[torch.arange(n), labels]
    confidence, prediction = probabilities.max(dim=1)
    correct = prediction.eq(labels).double()
    bins = (10 * confidence).long().clamp(max=9)
    error = 0.
    for bin_index in range(10):
        selected = bins == bin_index
        error += float((confidence[selected] - correct[selected]).sum().abs()) / n
    targets = torch.nn.functional.one_hot(labels, len(EMOTION_CLASSES))
    return {
        "ece_10": error,
        "nll": float(-actual.clamp_min(torch.finfo(actual.dtype).tiny).log().mean()),
        "brier": float((probabilities - targets).square().sum(1).mean()),
        "mean_confidence": float(confidence.mean()),
    }


def run(artifacts):
    torch.set_num_threads(4)
    cache = artifacts / "emotieff_transfer"
    output = cache / "fusion"
    original = read_json(cache / "result.json")
    _, val, face_rows = cached_inputs(artifacts, cache, original["protocol"])
    manifest_sha = original["protocol"]["features"]["face_provenance"]["manifest_sha256"]
    identities, labels, face_index, a22 = paired_a22_scores(artifacts, face_rows, val, manifest_sha)
    if val.ids != original["face_val_ids"] or list(identities) != original["full_val_ids"]:
        raise ValueError("Fusion validation IDs differ from the transfer experiment")
    person = a22[face_index]
    baseline = {"same_faces": ranked_metrics(val.labels, person), "full_validation": ranked_metrics(labels, a22)}
    records = []
    for seed in SEEDS:
        folder = cache / "stability" / "inverse_sqrt" / f"seed_{seed}"
        reference = read_json(folder / "result.json")
        best = (cache if seed == 42 else folder) / "best_model.pt"
        face_reference = reference["same_faces"]["emotiefflib_head"]
        full_reference = reference["full_validation"]["emotiefflib_with_a22_fallback"]
        if (sha(best) != reference["best_checkpoint_sha256"]
                or reference["protocol"] != (original["protocol"] | {"seed": seed})
                or face_reference["class_order"] != list(EMOTION_CLASSES)
                or full_reference["class_order"] != list(EMOTION_CLASSES)
                or reference["face_val_ids"] != val.ids or reference["full_val_ids"] != list(identities)):
            raise ValueError(f"Seed {seed} checkpoint, class order or validation identities differ")
        head = torch.nn.Linear(DIMENSION, len(EMOTION_CLASSES))
        chosen = load_checkpoint(best, head, "cpu")
        if chosen["config"] != reference["protocol"] or chosen["epoch"] != reference["best_epoch"]:
            raise ValueError(f"Seed {seed} checkpoint configuration differs")
        with torch.inference_mode():
            face = head.eval()(val.values).double().softmax(dim=1)
        methods = {
            "face": face,
            "face_50": .5 * face + .5 * person,
            "face_75": .75 * face + .25 * person,
            "reciprocal_rank": reciprocal_rank_fusion(face, person),
        }
        result = {"seed": seed, "checkpoint_sha256": sha(best), "same_faces": {}, "full_validation": {},
                  "face_subset_calibration": {"a22": calibration(val.labels, person)}}
        for method, scores in methods.items():
            combined = a22.clone()
            combined[face_index] = scores.double()
            result["same_faces"][method] = ranked_metrics(val.labels, scores)
            result["full_validation"][method] = ranked_metrics(labels, combined)
            if method != "reciprocal_rank":
                result["face_subset_calibration"][method] = calibration(val.labels, scores)
        if (result["same_faces"]["face"] != face_reference
                or result["full_validation"]["face"] != full_reference):
            raise ValueError(f"Seed {seed} face and fallback references were not reproduced")
        records.append(result)
        print(f"Seed {seed}: 1,017 paired faces and 2,106 total validation examples", flush=True)

    aggregate = {}
    for scope in baseline:
        aggregate[scope] = {}
        for method in records[0][scope]:
            summaries = [record[scope][method] for record in records]
            deltas = {
                metric: [record[scope][method][metric] - record[scope]["face"][metric] for record in records]
                for metric in METRICS
            }
            aggregate[scope][method] = summarize(summaries) | {
                "paired_delta_vs_face": {metric: {"mean": mean(values), "std": stdev(values), "per_seed": values}
                                         for metric, values in deltas.items()}
            }
    output.mkdir(exist_ok=True)
    write_json(output / "result.json", {
        "seeds": SEEDS, "a22_seed": 42, "class_order": EMOTION_CLASSES, "face_val_ids": val.ids,
        "full_val_ids": list(identities), "a22": baseline, "aggregate": aggregate, "per_seed": records,
        "cache_sha256": original["protocol"]["feature_db_sha"], "test_evaluations": 0,
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=Path("ml/artifacts"))
    run(parser.parse_args().artifacts)
