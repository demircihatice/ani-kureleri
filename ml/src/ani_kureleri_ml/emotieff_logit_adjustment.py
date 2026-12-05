"""Two fixed inference-only prior corrections on the existing 75/25 fusion."""
import argparse
from pathlib import Path

import torch

from .emotieff_stability import SEEDS, cached_inputs, summarize
from .emotieff_transfer import DIMENSION, paired_a22_scores, ranked_metrics
from .emotions import EMOTION_CLASSES
from .face_prepare import sha
from .train import load_checkpoint, write_json
from .transfer_stability import read_json


TAUS = (0., .05, .10)


def run(artifacts):
    torch.set_num_threads(4)
    cache = artifacts / "emotieff_transfer"
    original = read_json(cache / "result.json")
    fusion = read_json(cache / "fusion/result.json")
    protocol = original["protocol"]
    _, val, rows = cached_inputs(artifacts, cache, protocol)
    identities, labels, face_index, a22 = paired_a22_scores(
        artifacts, rows, val, protocol["features"]["face_provenance"]["manifest_sha256"])
    if (val.ids != fusion["face_val_ids"] or list(identities) != fusion["full_val_ids"]
            or tuple(fusion["seeds"]) != SEEDS or fusion["class_order"] != list(EMOTION_CLASSES)
            or fusion["cache_sha256"] != protocol["feature_db_sha"] or fusion["a22_seed"] != 42):
        raise ValueError("Fusion reference provenance differs")
    counts = torch.tensor([protocol["train_counts"][c] for c in EMOTION_CLASSES], dtype=torch.float64)
    log_prior = (counts / counts.sum()).log()
    per_seed = {}
    for seed, reference in zip(SEEDS, fusion["per_seed"], strict=True):
        folder = cache if seed == 42 else cache / "stability" / "inverse_sqrt" / f"seed_{seed}"
        checkpoint = folder / "best_model.pt"
        if reference["seed"] != seed or sha(checkpoint) != reference["checkpoint_sha256"]:
            raise ValueError(f"Seed {seed} checkpoint differs")
        head = torch.nn.Linear(DIMENSION, len(EMOTION_CLASSES))
        if load_checkpoint(checkpoint, head, "cpu")["config"] != (protocol | {"seed": seed}):
            raise ValueError(f"Seed {seed} model protocol differs")
        with torch.inference_mode():
            logits = head.eval()(val.values).double()
        methods = {}
        for tau in TAUS:
            face = (logits - tau * log_prior).softmax(dim=1)
            scores = .75 * face + .25 * a22[face_index]
            full = a22.clone()
            full[face_index] = scores
            result = {"same_faces": ranked_metrics(val.labels, scores),
                      "full_validation": ranked_metrics(labels, full)}
            if tau == 0 and any(result[scope] != reference[scope]["face_75"] for scope in result):
                raise ValueError(f"Seed {seed} does not reproduce baseline fusion")
            methods[f"{tau:.2f}"] = result
        per_seed[seed] = methods

    aggregate = {
        f"{tau:.2f}": {scope: summarize([methods[f"{tau:.2f}"][scope] for methods in per_seed.values()])
                       for scope in ("same_faces", "full_validation")} for tau in TAUS
    }
    output = cache / "minority_balance"
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "logit_adjustment.json", {
        "seeds": SEEDS, "taus": TAUS, "tau_rule": "face logits - tau * log(train face frequency)",
        "train_counts": protocol["train_counts"], "per_seed": per_seed, "aggregate": aggregate,
        "face_val_ids": val.ids, "full_val_ids": list(identities),
        "cache_sha256": protocol["feature_db_sha"], "feature_extraction_runs": 0, "test_evaluations": 0,
    })
    print("75/25 baseline reproduced; both fixed adjustments evaluated.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=Path("ml/artifacts"))
    run(parser.parse_args().artifacts)
