"""A24: A22 person-only protocol, effective-number loss; validation only."""
import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path

import torch

from .config import TrainingConfig
from .emotions import EMOTION_CLASSES
from .train import A22Config
from .train_context import run_comparison


@dataclass(frozen=True)
class A24Config(TrainingConfig):
    batch_size: int = 32
    epochs: int = 20
    class_weighting: str = "effective_number"
    pretrained: bool = True
    experiment_name: str = "A24_person_only_effective_number"
    patience: int = 5
    min_delta: float = 0.0001
    cpu_threads: int = 4

    def __post_init__(self):
        super().__post_init__()
        expected = asdict(A22Config())
        expected.update(class_weighting="effective_number", experiment_name="A24_person_only_effective_number")
        if asdict(self) != expected:
            raise ValueError("A24 yalnız A22 person policy + effective_number beta=0.999, batch=32 kullanır.")


def validate_effective_loss(criterion, train_counts):
    expected_counts = {"anger": 147, "shame": 99, "joy": 5311, "disgust": 109,
                       "sadness": 337, "surprise": 255, "fear": 108}
    rounded = {"anger": 1.105470, "shame": 1.603300, "joy": 0.151943,
               "disgust": 1.463384, "sadness": 0.528262, "surprise": 0.671432, "fear": 1.476209}
    weight = getattr(criterion, "weight", None)
    expected = torch.tensor([rounded[name] for name in EMOTION_CLASSES], dtype=torch.float32)
    if (train_counts != expected_counts or not isinstance(criterion, torch.nn.CrossEntropyLoss)
            or weight is None or weight.shape != expected.shape or weight.dtype != torch.float32
            or not torch.isfinite(weight).all() or not torch.allclose(weight.detach().cpu(), expected, rtol=0, atol=1e-6)):
        raise ValueError("A24 effective-number train counts / class order / weights doğrulanamadı.")
    return {"method": "effective_number", "beta": 0.999, "class_order": list(EMOTION_CLASSES),
            "rounded_reference_matches": True, "weight_device": str(weight.device),
            "weight_dtype": str(weight.dtype)}


def run_experiment(root, manifest, output, audit_path, reference_dir, config, *, progress=print, resume=False):
    if not isinstance(config, A24Config):
        raise ValueError("A24Config gerekli.")
    reference_config = json.loads((Path(reference_dir) / "config.json").read_text(encoding="utf-8"))
    expected = asdict(config)
    expected.update(class_weighting="inverse_sqrt", experiment_name="A22_person_only_baseline")
    if reference_config["training"] != expected or reference_config["effective_batch_size"] != config.batch_size:
        raise ValueError("A22 ve A24 arasında class_weighting dışında training policy farkı var.")
    return run_comparison(root, manifest, output, audit_path, reference_dir, config,
        progress=progress, resume=resume, validate_loss=validate_effective_loss)


def main(argv=None):
    parser = argparse.ArgumentParser(description="A24 person-only effective-number validation-only deneyi")
    for name in ("root", "manifest", "audit", "a22-reference", "config", "output-dir"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    config = A24Config(**json.loads(args.config.read_text(encoding="utf-8")))
    def log(message):
        print(message, flush=True)
        if args.output_dir.is_dir():
            with (args.output_dir / "progress.log").open("a", encoding="utf-8") as stream:
                stream.write(str(message) + "\n")
    run_experiment(args.root, args.manifest, args.output_dir, args.audit, args.a22_reference,
                   config, progress=log, resume=args.resume)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
