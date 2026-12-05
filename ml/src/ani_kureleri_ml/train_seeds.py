"""A25: reuse verified A22 validation seed 42; independently train 123/2026. No test."""
import argparse
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import shutil
import statistics

import torch

from .config import GoruntuAyarlari, TrainingConfig
from .dataset_audit import image_sha256
from .emotions import EMOTION_CLASSES
from .train import A22Config, write_json
from .train_context import read_a22_validation, run_comparison
from .training_protocol import make_loss


SEEDS = (42, 123, 2026)


@dataclass(frozen=True)
class A25Config(TrainingConfig):
    seed: int = 123
    batch_size: int = 32
    epochs: int = 20
    pretrained: bool = True
    experiment_name: str = "A25_person_only_seed_stability"
    patience: int = 5
    min_delta: float = 0.0001
    cpu_threads: int = 4

    def __post_init__(self):
        super().__post_init__()
        expected = asdict(A22Config()) | {"seed": self.seed, "experiment_name": self.experiment_name}
        if (self.seed not in SEEDS or self.experiment_name != "A25_person_only_seed_stability"
                or asdict(self) != expected):
            raise ValueError("A25 yalnız A22 policy ve seed 42/123/2026 kullanır.")


def check_reference_policy(snapshot, config):
    expected = asdict(config) | {"seed": 42, "experiment_name": "A22_person_only_baseline"}
    normalization = json.loads(json.dumps(asdict(GoruntuAyarlari())))
    if (snapshot["training"] != expected or snapshot["effective_batch_size"] != 32
            or snapshot["normalization"] != normalization):
        raise ValueError("A22 config/normalization A25 ile uyuşmuyor.")


def validate_inverse_loss(criterion, counts):
    expected_counts = dict(zip(EMOTION_CLASSES, [147, 99, 5311, 109, 337, 255, 108]))
    weight = getattr(criterion, "weight", None)
    expected = make_loss(A22Config(), expected_counts).weight
    if (counts != expected_counts or not isinstance(criterion, torch.nn.CrossEntropyLoss)
            or weight is None or weight.dtype != torch.float32 or weight.shape != expected.shape
            or not torch.allclose(weight.detach().cpu(), expected, rtol=0, atol=1e-7)):
        raise ValueError("A25 inverse-sqrt class weights uyuşmuyor.")
    return {"method": "inverse_sqrt", "class_order": list(EMOTION_CLASSES), "verified": True}


def verify_checkpoint(path, snapshot, history, validation):
    payload = torch.load(path, map_location="cpu", weights_only=True)
    best = max(history, key=lambda row: row["val_macro_f1"])
    if (payload["class_names"] != list(EMOTION_CLASSES) or payload["model_mode"] != "person"
            or payload["epoch"] != best["epoch"] or payload["validation_macro_f1"] != validation["macro_f1"]
            or best["val_macro_f1"] != validation["macro_f1"]
            or json.loads(json.dumps(payload["config"])) != snapshot
            or payload["model_state_dict"]["head.weight"].shape != (7, 512)
            or payload["model_state_dict"]["head.bias"].shape != (7,)
            or any(not torch.isfinite(value).all() for value in payload["model_state_dict"].values())):
        raise ValueError("A25 checkpoint/config/best validation uyuşmuyor.")
    return best


def verify_a22(root, manifest, audit_path, reference_dir, config):
    reference_dir, root, manifest = Path(reference_dir), Path(root), Path(manifest)
    snapshot = json.loads((reference_dir / "config.json").read_text(encoding="utf-8"))
    check_reference_policy(snapshot, config)
    manifest_hash = image_sha256(manifest)
    annotation_hash = image_sha256(root / "Annotations/Annotations.mat")
    reference = read_a22_validation(reference_dir, manifest_hash, annotation_hash)
    audit = json.loads(Path(audit_path).read_text(encoding="utf-8"))
    if (audit["manifest_sha256"] != manifest_hash or audit["audit"]["invalid_bbox"]
            or audit["audit"]["cross_split_hash_groups"]
            or snapshot["counts"] != {"train": 6366, "val": 2106, "test": 3771}):
        raise ValueError("A25 A20 audit/hash/count uyuşmuyor.")
    criterion = torch.nn.CrossEntropyLoss(weight=torch.tensor(snapshot["class_weights"], dtype=torch.float32))
    validate_inverse_loss(criterion, snapshot["train_class_counts"])
    history = json.loads((reference_dir / "history.json").read_text(encoding="utf-8"))
    best = verify_checkpoint(reference_dir / "best_model.pt", snapshot, history, reference["validation"])
    provenance = snapshot["pretrained"]
    if not provenance["verified"] or image_sha256(Path(provenance["cache_path"])) != provenance["sha256"]:
        raise ValueError("A22 pretrained cache hash uyuşmuyor.")
    reference["source_sha256"]["best_model.pt"] = image_sha256(reference_dir / "best_model.pt")
    return snapshot, reference, best


def reuse_seed42(reference_dir, output, snapshot, reference, best):
    output, reference_dir = Path(output), Path(reference_dir)
    output.mkdir(parents=True, exist_ok=True)
    # Explicit allowlist: never copy/read A22 result.json or test artifacts.
    source_hashes = dict(reference["source_sha256"])
    for name in ("best_model.pt", "history.json", "final_validation.json",
                 "validation_confusion.png", "validation_confusion.json"):
        source_hashes[name] = image_sha256(reference_dir / name)
        temporary = output / (name + ".tmp")
        shutil.copy2(reference_dir / name, temporary)
        temporary.replace(output / name)
        if image_sha256(output / name) != source_hashes[name]:
            raise ValueError("A22 artifact copy hash uyuşmuyor.")
    write_json(output / "config.json", {"reused_from_a22": True, "original_config": snapshot,
        "source_sha256": source_hashes, "test_policy": "No test operation in A25"})
    result = {"seed": 42, "reused_from_a22": True, "best_epoch": reference["best_epoch"],
        "epochs_completed": len(json.loads((reference_dir / "history.json").read_text(encoding="utf-8"))),
        "best_validation": reference["validation"],
        "best_epoch_train_macro_f1": best["train_macro_f1"],
        "train_val_macro_f1_gap": reference["train_val_macro_f1_gap"],
        "manifest_sha256": snapshot["manifest_sha256"], "annotation_sha256": snapshot["annotation_sha256"],
        "source_sha256": source_hashes, "checkpoint_sha256": source_hashes["best_model.pt"],
        "test_evaluations": 0, "test_loader_created": False, "test_used_for_tuning": False}
    write_json(output / "result.json", result)
    return result


def run_seed(root, manifest, output, audit_path, reference_dir, config, *, progress=print, resume=False):
    if config.seed not in (123, 2026):
        raise ValueError("Seed 42 A22'den yeniden kullanılır; tekrar training yasak.")
    reference = json.loads((Path(reference_dir) / "config.json").read_text(encoding="utf-8"))
    check_reference_policy(reference, config)
    cache = Path(reference["pretrained"]["cache_path"]).parent.parent
    return run_comparison(root, manifest, output, audit_path, reference_dir, config,
        progress=progress, resume=resume, validate_loss=validate_inverse_loss, pretrained_cache=cache)


def read_seed(directory, seed, snapshot, reference):
    directory = Path(directory)
    result = json.loads((directory / "result.json").read_text(encoding="utf-8"))
    if (result["test_evaluations"] != 0 or result["test_loader_created"] or result["test_used_for_tuning"]
            or any(directory.glob("*test*"))):
        raise ValueError("A25 seed artifact'inde test kullanımı var.")
    if seed == 42:
        if (not result["reused_from_a22"] or result["seed"] != 42
                or any(result["source_sha256"].get(name) != digest for name, digest in reference["source_sha256"].items())
                or result["best_validation"] != reference["validation"]):
            raise ValueError("Seed 42 reuse provenance değişmiş.")
        reuse_config = json.loads((directory / "config.json").read_text(encoding="utf-8"))
        if reuse_config["original_config"] != snapshot:
            raise ValueError("Seed 42 kaynak config değişmiş.")
        for name in ("best_model.pt", "history.json", "final_validation.json", "validation_confusion.png", "validation_confusion.json"):
            if image_sha256(directory / name) != result["source_sha256"][name]:
                raise ValueError("Seed 42 kopyası değişmiş.")
    else:
        config = json.loads((directory / "config.json").read_text(encoding="utf-8"))
        expected = asdict(A25Config(seed=seed))
        if (config["training"] != expected or config["manifest_sha256"] != snapshot["manifest_sha256"]
                or config["annotation_sha256"] != snapshot["annotation_sha256"]
                or config["environment"] != snapshot["environment"]
                or config["normalization"] != snapshot["normalization"]
                or config["pretrained"]["sha256"] != snapshot["pretrained"]["sha256"]
                or config["trainable_parameters"] != 3591
                or result["counts"] != {"train": 6366, "val": 2106}
                or not result["backbone_unchanged"] or not result["inputs_unchanged"] or result["nan_inf_found"]):
            raise ValueError("A25 tamamlanmış seed config/hash/sanity uyuşmuyor.")
        history = json.loads((directory / "history.json").read_text(encoding="utf-8"))
        best = verify_checkpoint(directory / "best_model.pt", config, history, result["best_validation"])
        if (result["best_epoch"] != best["epoch"] or result["epochs_completed"] != len(history)
                or result["best_epoch_train_macro_f1"] != best["train_macro_f1"]
                or result["train_val_macro_f1_gap"] != best["train_macro_f1"] - result["best_validation"]["macro_f1"]):
            raise ValueError("A25 best epoch/train metric/gap uyuşmuyor.")
    val = result["best_validation"]
    return {"seed": seed, "reused_from_a22": seed == 42, "best_epoch": result["best_epoch"],
        "epochs_completed": result["epochs_completed"], "validation_loss": val["loss"],
        "accuracy": val["accuracy"], "macro_f1": val["macro_f1"], "balanced_accuracy": val["balanced_accuracy"],
        "train_macro_f1": result["best_epoch_train_macro_f1"], "gap": result["train_val_macro_f1_gap"],
        "per_class": val["per_class"], "checkpoint": str(directory / "best_model.pt"),
        "checkpoint_sha256": image_sha256(directory / "best_model.pt")}


def aggregate_seeds(rows):
    if len(rows) != 3 or {row["seed"] for row in rows} != set(SEEDS):
        raise ValueError("Aggregate tam olarak seed 42,123,2026 gerektirir.")
    rows = sorted(rows, key=lambda row: SEEDS.index(row["seed"]))
    for row in rows:
        for name in ("macro_f1", "accuracy", "balanced_accuracy"):
            if not math.isfinite(row[name]) or not 0 <= row[name] <= 1:
                raise ValueError("Aggregate metric finite ve 0–1 olmalı.")
        if set(row["per_class"]) != set(EMOTION_CLASSES):
            raise ValueError("Aggregate sınıf sırası/kümesi geçersiz.")
        for name in EMOTION_CLASSES:
            for metric in ("f1", "recall"):
                value = row["per_class"][name][metric]
                if not math.isfinite(value) or not 0 <= value <= 1:
                    raise ValueError("Aggregate sınıf metriği geçersiz.")
            if row["per_class"][name]["support"] != rows[0]["per_class"][name]["support"]:
                raise ValueError("Seed validation support farklı.")
    def stats(values):
        return {"mean": statistics.mean(values), "std": statistics.stdev(values), "min": min(values), "max": max(values)}
    shame = {str(row["seed"]): {metric: row["per_class"]["shame"][metric] for metric in ("f1", "recall")} for row in rows}
    return {"seeds": {str(row["seed"]): row for row in rows}, "std_definition": "sample standard deviation, ddof=1, n=3",
        "aggregate": {name: stats([row[name] for row in rows]) for name in ("macro_f1", "balanced_accuracy", "accuracy")},
        "per_class_f1": {name: stats([row["per_class"][name]["f1"] for row in rows]) for name in EMOTION_CLASSES},
        "shame": shame, "shame_all_zero": all(value["f1"] == 0 and value["recall"] == 0 for value in shame.values()),
        "test_evaluations": 0, "test_loader_created": False}


def run_all(root, manifest, output, audit_path, reference_dir, config, *, progress=print, resume=False):
    output, root, reference_dir = Path(output).resolve(), Path(root).resolve(), Path(reference_dir).resolve()
    if (output.is_relative_to(root) or output.is_relative_to(reference_dir) or (output.exists() and not resume)):
        raise ValueError("A25 yeni output veya açık resume gerektirir; dataset/A22 içine yazılmaz.")
    torch.set_num_threads(config.cpu_threads)
    snapshot, reference, best = verify_a22(root, manifest, audit_path, reference_dir, config)
    descriptor = {"seeds": list(SEEDS), "training": asdict(config), "manifest_sha256": snapshot["manifest_sha256"],
        "annotation_sha256": snapshot["annotation_sha256"], "a22_source_sha256": reference["source_sha256"],
        "test_policy": "No test Dataset/DataLoader/evaluation in A25"}
    if output.exists():
        if json.loads((output / "config.json").read_text(encoding="utf-8")) != descriptor:
            raise ValueError("A25 resume protocol veya kaynak hash değişmiş.")
    else:
        output.mkdir(parents=True)
        write_json(output / "config.json", descriptor)
    reused = output / "seed_42"
    if not (reused / "result.json").is_file():
        reuse_seed42(reference_dir, reused, snapshot, reference, best)
        progress("Seed 42: A22 config/hash/checkpoint doğrulandı; validation sonucu yeniden kullanıldı.")
    else:
        read_seed(reused, 42, snapshot, reference)
    for seed in (123, 2026):
        directory = output / f"seed_{seed}"
        if (directory / "result.json").is_file():
            read_seed(directory, seed, snapshot, reference)
            progress(f"Seed {seed}: tamamlanmış kayıt doğrulandı, training tekrarlanmadı.")
            continue
        seed_resume = directory.exists()
        if seed_resume:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
            shutil.copy2(directory / "history.json", directory / f"history_before_resume_{stamp}.json")
        def log_seed(message, seed=seed, directory=directory):
            progress(f"[seed {seed}] {message}")
            if directory.is_dir():
                with (directory / "progress.log").open("a", encoding="utf-8") as stream:
                    stream.write(str(message) + "\n")
        run_seed(root, manifest, directory, audit_path, reference_dir, replace(config, seed=seed),
                 progress=log_seed, resume=seed_resume)
    summary = aggregate_seeds([read_seed(output / f"seed_{seed}", seed, snapshot, reference) for seed in SEEDS])
    if (image_sha256(manifest) != descriptor["manifest_sha256"]
            or image_sha256(root / "Annotations/Annotations.mat") != descriptor["annotation_sha256"]):
        raise ValueError("A25 manifest/annotation değişmiş.")
    summary["inputs_unchanged"] = True
    write_json(output / "aggregate.json", summary)
    progress(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description="A25 A22 validation stability across seeds; no test")
    for name in ("root", "manifest", "audit", "a22-reference", "config", "output-dir"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    config = A25Config(**json.loads(args.config.read_text(encoding="utf-8")))
    def log(message):
        print(message, flush=True)
        if args.output_dir.is_dir():
            with (args.output_dir / "progress.log").open("a", encoding="utf-8") as stream:
                stream.write(str(message) + "\n")
    run_all(args.root, args.manifest, args.output_dir, args.audit, args.a22_reference,
            config, progress=log, resume=args.resume)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
