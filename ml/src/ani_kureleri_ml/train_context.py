"""A23 CLI and shared validation-only experiment runner; no test evaluation."""
import argparse
import ctypes
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import time

import torch

from .clean_dataset import CleanManifestDataset, load_clean_manifest
from .config import GoruntuAyarlari, TrainingConfig
from .dataset_audit import image_sha256
from .emotions import EMOTION_CLASSES
from .train import (BestValidation, assert_finite_state, capture_training_state, environment,
                    load_checkpoint, make_optimizer, make_split_loader, restore_training_state,
                    run_epoch, save_checkpoint, save_confusion, verify_pretrained, write_json)
from .training_protocol import make_loss, make_model, seed_everything


@dataclass(frozen=True)
class A23Config(TrainingConfig):
    batch_size: int = 16
    epochs: int = 20
    model_mode: str = "person_context"
    pretrained: bool = True
    experiment_name: str = "A23_person_context"
    patience: int = 5
    min_delta: float = 0.0001
    cpu_threads: int = 4

    def __post_init__(self):
        super().__post_init__()
        if (self.model_mode != "person_context" or not self.pretrained or not self.freeze_backbone
                or self.class_weighting != "inverse_sqrt" or self.experiment_name != "A23_person_context"):
            raise ValueError("A23 frozen pretrained person_context / inverse_sqrt gerektirir.")
        if (self.seed != 42 or self.learning_rate != 0.001 or self.weight_decay != 0.0001
                or self.epochs != 20 or self.patience != 5 or self.min_delta != 0.0001
                or self.batch_size not in (16, 32) or self.cpu_threads < 1):
            raise ValueError("A23 sabit A22 karşılaştırma policy'si değiştirilemez.")


def available_ram_bytes():
    if os.name == "nt":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                (name, ctypes.c_ulonglong) for name in ("total_phys", "avail_phys", "total_page",
                    "avail_page", "total_virtual", "avail_virtual", "avail_extended")]
        status = MemoryStatus()
        status.length = ctypes.sizeof(status)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            raise OSError("Available RAM okunamadı.")
        return status.avail_phys
    return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")


def make_train_val_loader(dataset, config):
    if dataset.split not in ("train", "val"):
        raise ValueError("Validation deneyinde test loader yasak; yalnız train/val.")
    return make_split_loader(dataset, config, dataset.split)


def run_train_val_epoch(model, loader, criterion, device, *, model_mode="person_context", **kwargs):
    if loader.dataset.split not in ("train", "val"):
        raise ValueError("Validation deneyinde test evaluation yasak; yalnız train/val.")
    if model_mode not in ("person", "person_context") or model.mode != model_mode:
        raise ValueError("Validation model mode config ile uyuşmuyor.")
    return run_epoch(model, loader, criterion, device, **kwargs)


def read_a22_validation(directory, manifest_hash, annotation_hash):
    """Only validation + history/config; never read A22 test/result metrics."""
    directory = Path(directory)
    paths = [directory / name for name in ("config.json", "history.json", "final_validation.json")]
    config, history, validation = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
    if (config["manifest_sha256"] != manifest_hash or config["annotation_sha256"] != annotation_hash
            or config["training"]["model_mode"] != "person" or validation["samples"] != 2106):
        raise ValueError("A22 validation referansı aynı person baseline / manifest olmalı.")
    best = max(history, key=lambda row: row["val_macro_f1"])
    if best["val_macro_f1"] != validation["macro_f1"]:
        raise ValueError("A22 best validation/history uyuşmuyor.")
    return {"best_epoch": best["epoch"], "validation": validation,
            "train_val_macro_f1_gap": best["train_macro_f1"] - validation["macro_f1"],
            "batch_size": config["effective_batch_size"],
            "source_sha256": {path.name: image_sha256(path) for path in paths}}


def compare_validation(reference, validation):
    baseline = reference["validation"]
    return {"delta": {name: validation[name] - baseline[name]
                       for name in ("macro_f1", "balanced_accuracy", "accuracy")},
            "per_class_delta": {name: {metric: validation["per_class"][name][metric] -
                baseline["per_class"][name][metric] for metric in ("precision", "recall", "f1")}
                for name in EMOTION_CLASSES}}


def completed_training_history(path, payload, config):
    """Recover selection after interruption during final validation, without retraining."""
    path = Path(path)
    if not path.is_file():
        return None
    history = json.loads(path.read_text(encoding="utf-8"))
    if not history:
        return None
    selection = BestValidation(config.patience, config.min_delta)
    best_epoch = None
    stopped = False
    for epoch, row in enumerate(history, 1):
        if (row["epoch"] != epoch or epoch > config.epochs or stopped
                or row["val_macro_f1"] != row["val"]["macro_f1"]
                or row["train_macro_f1"] != row["train"]["macro_f1"]):
            raise ValueError("Resume history sırası veya metric tutarsız.")
        is_best, stopped = selection.update(row["val_macro_f1"])
        if is_best:
            best_epoch = epoch
        if row["best_checkpoint_updated"] != is_best or row["patience_used"] != selection.bad_epochs:
            raise ValueError("Resume history selection/patience tutarsız.")
    if not stopped and len(history) < config.epochs:
        return None
    checkpoint_history = json.loads(json.dumps(payload["training_state"]["history"]))
    if (best_epoch != payload["epoch"] or selection.best != payload["validation_macro_f1"]
            or checkpoint_history != history[:best_epoch]):
        raise ValueError("Tamamlanmış history best checkpoint ile uyuşmuyor.")
    return selection, history


def run_comparison(root, manifest, output, audit_path, reference_dir, config, *, progress=print, resume=False,
                   validate_loss=None, pretrained_cache=None):
    label = config.experiment_name.split("_", 1)[0]
    root, manifest, output = Path(root).resolve(), Path(manifest).resolve(), Path(output).resolve()
    if output.is_relative_to(root) or output == Path(reference_dir).resolve() or (output.exists() and not resume):
        raise ValueError("Validation output dataset/A22 dışında yeni bir klasör olmalı.")
    previous = None
    if resume:
        if not output.is_dir() or (output / "result.json").exists() or (output / "test_evaluation_started.json").exists():
            raise ValueError("Resume yalnız tamamlanmamış validation deneyinde yapılabilir.")
        previous = json.loads((output / "config.json").read_text(encoding="utf-8"))
        if asdict(config) != previous["training"]:
            raise ValueError("Validation resume config değiştirilemez.")
    seed_everything(config.seed)
    torch.set_num_threads(config.cpu_threads)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    env = environment(device)
    ram = available_ram_bytes()
    progress(json.dumps(env | {"available_ram_bytes": ram}, ensure_ascii=False))
    manifest_hash = image_sha256(manifest)
    annotation = root / "Annotations" / "Annotations.mat"
    annotation_hash = image_sha256(annotation)
    reference = read_a22_validation(reference_dir, manifest_hash, annotation_hash)
    if previous is not None and (previous["environment"] != env or previous["manifest_sha256"] != manifest_hash
            or previous["annotation_sha256"] != annotation_hash or previous["a22_reference"] != reference):
        raise ValueError("Validation resume girdileri/ortam/referans değişmiş.")
    # All-split metadata only for hash isolation. No test Dataset/DataLoader is constructed.
    records = load_clean_manifest(root, manifest)
    counts = {split: sum(row.split == split for row in records) for split in ("train", "val", "test")}
    if counts != {"train": 6366, "val": 2106, "test": 3771}:
        raise ValueError("A20 clean sample sayımları uyuşmuyor.")
    audit = json.loads(Path(audit_path).read_text(encoding="utf-8"))
    if (audit["manifest_sha256"] != manifest_hash or audit["audit"]["invalid_bbox"]
            or audit["audit"]["cross_split_hash_groups"]):
        raise ValueError("A20 audit/manifest doğrulanamadı.")
    for row in records:
        if (row.image_size is None or math.floor(row.bbox[2]) <= math.ceil(row.bbox[0])
                or math.floor(row.bbox[3]) <= math.ceil(row.bbox[1])):
            raise ValueError("Clean bbox pixel crop geçersiz.")
    train_dataset = CleanManifestDataset(root, manifest, "train", _records=records)
    val_dataset = CleanManifestDataset(root, manifest, "val", _records=records)
    output.mkdir(parents=True, exist_ok=resume)
    torch.hub.set_dir(str(pretrained_cache or (output.parent / "pretrained")))
    model = make_model(config)
    provenance = verify_pretrained(model)
    if any(p.requires_grad for p in model.backbone.parameters()) or model.backbone.training:
        raise ValueError("Validation backbone/BN frozen değil.")
    backbone_before = {key: value.detach().cpu().clone() for key, value in model.backbone.state_dict().items()}
    model.to(device)
    criterion = make_loss(config, train_dataset.class_counts).to(device=device, dtype=torch.float32)
    loss_validation = validate_loss(criterion, train_dataset.class_counts) if validate_loss else None
    snapshot = {"experiment": config.experiment_name, "training": asdict(config), "environment": env,
        "available_ram_bytes_at_start": ram, "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "dataset_root": str(root), "manifest": str(manifest), "manifest_sha256": manifest_hash,
        "annotation_sha256": annotation_hash, "counts": counts, "class_names": list(EMOTION_CLASSES),
        "train_class_counts": train_dataset.class_counts, "class_weights": criterion.weight.cpu().tolist(),
        "normalization": asdict(GoruntuAyarlari()), "pretrained": provenance, "optimizer": "AdamW",
        "trainable_parameters": sum(p.numel() for p in model.parameters() if p.requires_grad),
        "effective_batch_size": config.batch_size, "a22_reference": reference,
        "shared_backbone": config.model_mode == "person_context", "loss_validation": loss_validation,
        "test_policy": f"test Dataset/DataLoader/evaluation forbidden throughout {label}"}
    if previous is None:
        write_json(output / "config.json", snapshot)
    else:
        snapshot = previous
    train_loader, val_loader = [make_train_val_loader(dataset, config) for dataset in (train_dataset, val_dataset)]
    optimizer = make_optimizer(model, config)
    selection = BestValidation(config.patience, config.min_delta)
    history, best_epoch, best_train = [], None, None
    first_epoch = 1
    if resume:
        payload = load_checkpoint(output / "best_model.pt", model, device)
        selection, history = restore_training_state(payload, optimizer, train_loader, val_loader)
        best_epoch, best_train, first_epoch = payload["epoch"], history[-1]["train"], payload["epoch"] + 1
        finished = completed_training_history(output / "history.json", payload, config)
        if finished is not None:
            selection, history = finished
            best_train, first_epoch = history[best_epoch - 1]["train"], len(history) + 1
            progress(f"Training history tamamlanmış: {len(history)} epoch; training tekrarlanmıyor, yalnız final validation.")
        write_json(output / "history.json", history)
        progress(f"Tam optimizer/RNG resume: best epoch {best_epoch}; sıradaki epoch {first_epoch}.")
    progress(f"{label} train/val only: batch={config.batch_size}, train={len(train_dataset)}, val={len(val_dataset)}")
    start = time.monotonic()
    last_epoch = first_epoch - 1 if selection.bad_epochs >= config.patience else config.epochs
    for epoch in range(first_epoch, last_epoch + 1):
        train = run_train_val_epoch(model, train_loader, criterion, device, optimizer=optimizer,
                                    model_mode=config.model_mode, progress=progress, name=f"epoch {epoch} train")
        validation = run_train_val_epoch(model, val_loader, criterion, device,
                                         model_mode=config.model_mode, progress=progress, name=f"epoch {epoch} val")
        is_best, stop = selection.update(validation["macro_f1"])
        if is_best:
            best_epoch, best_train = epoch, train
        history.append({"epoch": epoch, "train_loss": train["loss"], "train_macro_f1": train["macro_f1"],
            "val_loss": validation["loss"], "val_macro_f1": validation["macro_f1"],
            "val_balanced_accuracy": validation["balanced_accuracy"], "val_accuracy": validation["accuracy"],
            "train": train, "val": validation, "best_checkpoint_updated": is_best,
            "patience_used": selection.bad_epochs})
        if is_best:
            save_checkpoint(output / "best_model.pt", model, epoch, validation["macro_f1"], snapshot,
                training_state=capture_training_state(optimizer, selection, history, train_loader, val_loader))
        write_json(output / "history.json", history)
        progress(f"Epoch {epoch}: train F1={train['macro_f1']:.6f}, val F1={validation['macro_f1']:.6f}, best={selection.best:.6f}, patience={selection.bad_epochs}/{config.patience}")
        assert_finite_state(model)
        if stop:
            progress("Validation Macro-F1 early stopping tetiklendi.")
            break
    payload = load_checkpoint(output / "best_model.pt", model, device)
    if payload["epoch"] != best_epoch or any(not torch.equal(value.cpu(), backbone_before[key])
            for key, value in model.backbone.state_dict().items()):
        raise ValueError("Best epoch veya frozen backbone değişmiş.")
    final_val = run_train_val_epoch(model, val_loader, criterion, device, model_mode=config.model_mode,
                                    progress=progress, name="best validation")
    if abs(final_val["macro_f1"] - payload["validation_macro_f1"]) > 1e-12:
        raise ValueError("Best validation skoru yeniden üretilemedi.")
    write_json(output / "final_validation.json", final_val)
    save_confusion(final_val, output / "validation_confusion", f"{label} - Best validation confusion matrix")
    if image_sha256(manifest) != manifest_hash or image_sha256(annotation) != annotation_hash:
        raise ValueError("Manifest/orijinal annotation değişmiş.")
    gap = best_train["macro_f1"] - final_val["macro_f1"]
    result = {"experiment": config.experiment_name, "environment": env,
        "available_ram_bytes_at_start": snapshot["available_ram_bytes_at_start"],
        "counts": {"train": counts["train"], "val": counts["val"]}, "batch_size": config.batch_size,
        "epochs_completed": len(history), "best_epoch": best_epoch, "early_stopped": len(history) < config.epochs,
        "best_validation": final_val, "a22_reference": reference, **compare_validation(reference, final_val),
        "best_epoch_train_macro_f1": best_train["macro_f1"], "train_val_macro_f1_gap": gap,
        "gap_delta_vs_a22": gap - reference["train_val_macro_f1_gap"],
        "elapsed_seconds": time.monotonic() - start, "resumed_from_epoch": first_epoch - 1,
        "test_evaluations": 0, "test_loader_created": False, "test_used_for_tuning": False,
        "backbone_unchanged": True, "inputs_unchanged": True, "nan_inf_found": False,
        "checkpoint": str(output / "best_model.pt")}
    write_json(output / "result.json", result)
    progress(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="A23 person+context validation-only karşılaştırması")
    for name in ("root", "manifest", "audit", "a22-reference", "config", "output-dir"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    config = A23Config(**json.loads(args.config.read_text(encoding="utf-8")))
    def log(message):
        print(message, flush=True)
        if args.output_dir.is_dir():
            with (args.output_dir / "progress.log").open("a", encoding="utf-8") as stream:
                stream.write(str(message) + "\n")
    run_comparison(args.root, args.manifest, args.output_dir, args.audit, args.a22_reference,
                   config, progress=log, resume=args.resume)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
