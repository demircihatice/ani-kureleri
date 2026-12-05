"""A22: frozen pretrained person-only baseline; test yalnız seçimin ardından açılır."""
import argparse
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import random
import time
from urllib.parse import urlparse

import torch
import numpy as np
from torch.utils.data import DataLoader
import torchvision
from torchvision.models import ResNet18_Weights

from .clean_dataset import CleanManifestDataset, load_clean_manifest
from .config import GoruntuAyarlari, TrainingConfig
from .dataset_audit import image_sha256
from .emotions import EMOTION_CLASSES
from .metrics import A20_MAJORITY_BASELINE, classification_metrics
from .training_protocol import make_loss, make_model, seed_everything, seed_worker


@dataclass(frozen=True)
class A22Config(TrainingConfig):
    batch_size: int = 32
    epochs: int = 20
    pretrained: bool = True
    experiment_name: str = "A22_person_only_baseline"
    patience: int = 5
    min_delta: float = 0.0001
    cpu_threads: int = 4

    def __post_init__(self):
        super().__post_init__()
        if self.model_mode != "person" or not self.freeze_backbone or not self.pretrained or self.class_weighting != "inverse_sqrt":
            raise ValueError("A22 yalnız frozen pretrained person / inverse_sqrt baseline'ıdır.")
        if self.batch_size not in (16, 32) or self.epochs > 20 or self.patience != 5:
            raise ValueError("A22 batch 32 (OOM fallback 16), en çok 20 epoch, patience 5 kullanır.")
        if not math.isfinite(self.min_delta) or self.min_delta < 0 or self.cpu_threads < 1:
            raise ValueError("Early stopping/CPU thread ayarı geçersiz.")


@dataclass
class BestValidation:
    patience: int = 5
    min_delta: float = 0.0001
    best: float = -math.inf
    anchor: float = -math.inf
    bad_epochs: int = 0

    def __post_init__(self):
        if self.patience < 1 or not math.isfinite(self.min_delta) or self.min_delta < 0:
            raise ValueError("Early stopping patience/min_delta geçersiz.")

    def update(self, score):
        if not math.isfinite(score) or not 0 <= score <= 1:
            raise ValueError("Validation Macro-F1 finite ve 0–1 olmalı.")
        best = score > self.best
        if best:
            self.best = score  # Checkpoint daima en yüksek skor; min_delta ile gizlenmez.
        if score > self.anchor + self.min_delta:
            self.anchor, self.bad_epochs = score, 0
        else:
            self.bad_epochs += 1
        return best, self.bad_epochs >= self.patience


def write_json(path, value):
    """Uzun deneyde history/config kesik JSON bırakmaması için aynı klasörde atomik yazım."""
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


def assert_finite_state(model):
    if any(not torch.isfinite(v).all() for v in model.state_dict().values()):
        raise ValueError("Model state NaN/Inf içeriyor.")


def make_optimizer(model, config):
    params = [p for p in model.parameters() if p.requires_grad]
    if not params:
        raise ValueError("Trainable parametre yok.")
    return torch.optim.AdamW(params, lr=config.learning_rate, weight_decay=config.weight_decay)


def save_checkpoint(path, model, epoch, score, snapshot, *, training_state=None):
    assert_finite_state(model)
    if epoch < 1 or not math.isfinite(score) or not 0 <= score <= 1:
        raise ValueError("Checkpoint epoch/skor geçersiz.")
    payload = {"model_state_dict": {k: v.detach().cpu().clone() for k, v in model.state_dict().items()},
        "epoch": epoch, "validation_macro_f1": score, "config": snapshot,
        "class_names": list(EMOTION_CLASSES), "model_mode": getattr(model, "mode", "person")}
    if training_state is not None:
        payload["training_state"] = training_state
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    torch.save(payload, temporary)
    temporary.replace(path)


def load_checkpoint(path, model, device):
    payload = torch.load(path, map_location="cpu", weights_only=True)
    if payload.get("class_names") != list(EMOTION_CLASSES) or payload.get("model_mode") != getattr(model, "mode", "person"):
        raise ValueError("Checkpoint sınıf/mode sözleşmesi geçersiz.")
    if not isinstance(payload.get("epoch"), int) or payload["epoch"] < 1 or not math.isfinite(payload.get("validation_macro_f1", math.nan)):
        raise ValueError("Checkpoint metadata geçersiz.")
    model.load_state_dict(payload["model_state_dict"], strict=True)
    assert_finite_state(model)
    model.to(device)
    return payload


def capture_training_state(optimizer, selection, history, train_loader, val_loader):
    numpy_state = np.random.get_state()
    return {"version": 1, "optimizer": optimizer.state_dict(), "selection": asdict(selection),
        "history": history, "python_rng": random.getstate(),
        "numpy_rng": [numpy_state[0], numpy_state[1].tolist(), *numpy_state[2:]],
        "torch_rng": torch.get_rng_state(),
        "cuda_rng": torch.cuda.get_rng_state_all() if torch.cuda.is_available() else [],
        "train_generator": train_loader.generator.get_state(), "val_generator": val_loader.generator.get_state()}


def restore_training_state(payload, optimizer, train_loader, val_loader):
    state = payload.get("training_state")
    if not state or state.get("version") != 1:
        raise ValueError("Checkpoint optimizer/RNG durumu içermiyor; tam resume yapılamaz.")
    history = state["history"]
    if not history or history[-1]["epoch"] != payload["epoch"]:
        raise ValueError("Resume history/epoch uyuşmuyor.")
    optimizer.load_state_dict(state["optimizer"])
    selection = BestValidation(**state["selection"])
    if selection.best != payload["validation_macro_f1"]:
        raise ValueError("Resume best skoru uyuşmuyor.")
    train_loader.generator.set_state(state["train_generator"])
    val_loader.generator.set_state(state["val_generator"])
    random.setstate(state["python_rng"])
    n = state["numpy_rng"]
    np.random.set_state((n[0], np.array(n[1], dtype=np.uint32), n[2], n[3], n[4]))
    torch.set_rng_state(state["torch_rng"])
    if state["cuda_rng"]:
        torch.cuda.set_rng_state_all(state["cuda_rng"])
    return selection, history


def verify_pretrained(model):
    """Resmi torchvision state ile her backbone tensörünü ve cache dosya hash'ini doğrular."""
    weights = ResNet18_Weights.IMAGENET1K_V1
    reference = weights.get_state_dict(progress=True, check_hash=True)
    compared = 0
    legacy_counters = []
    for name, value in model.backbone.state_dict().items():
        # Resmî eski ImageNet checkpoint'i BN num_batches_tracked içermeyebilir.
        # torchvision bunları sıfır başlatır; öğrenilmiş parametreler esnetilmez.
        if name not in reference and name.endswith("num_batches_tracked") and not value.any():
            legacy_counters.append(name)
            continue
        if name not in reference or not torch.equal(value.cpu(), reference[name]):
            raise ValueError(f"Pretrained backbone doğrulanamadı: {name}")
        compared += 1
    filename = Path(urlparse(weights.url).path).name
    cache = Path(torch.hub.get_dir()) / "checkpoints" / filename
    digest = image_sha256(cache)
    expected_prefix = filename.rsplit("-", 1)[1].split(".")[0]
    if not digest.startswith(expected_prefix):
        raise ValueError("Pretrained cache SHA-256 resmi dosya kimliğiyle uyuşmuyor.")
    return {"name": str(weights), "url": weights.url, "cache_path": str(cache),
            "sha256": digest, "backbone_tensors_compared": compared,
            "legacy_zero_bn_counters": legacy_counters, "verified": True}


def make_split_loader(dataset, config, split):
    generator = torch.Generator().manual_seed(config.seed + (0 if split == "train" else 1 if split == "val" else 2))
    return DataLoader(dataset, batch_size=config.batch_size, shuffle=split == "train",
        num_workers=config.num_workers, worker_init_fn=seed_worker, generator=generator,
        drop_last=False, pin_memory=torch.cuda.is_available())


def run_epoch(model, loader, criterion, device, *, optimizer=None, progress=print, name="eval"):
    training = optimizer is not None
    if training and loader.dataset.split != "train":
        raise ValueError("Optimizer yalnız train loader ile çalışabilir.")
    model.train(training)
    targets, predictions = [], []
    numerator = denominator = 0.0
    start = time.monotonic()
    with torch.set_grad_enabled(training):
        for index, batch in enumerate(loader, 1):
            if set(batch["split"]) != {loader.dataset.split}:
                raise ValueError("Loader başka splitten örnek yükledi.")
            x, labels = batch["person"].to(device), batch["label"].to(device)
            if not torch.isfinite(x).all():
                raise ValueError("Input NaN/Inf içeriyor.")
            if training:
                optimizer.zero_grad(set_to_none=True)
            if getattr(model, "mode", "person") == "person_context":
                context = batch["context"].to(device)
                if context.shape != x.shape or not torch.isfinite(context).all():
                    raise ValueError("Context input shape/finite kontrolü başarısız.")
                logits = model(x, context)
            else:
                logits = model(x)
            if logits.shape != (len(labels), len(EMOTION_CLASSES)) or not torch.isfinite(logits).all():
                raise ValueError("Logits sözleşmesi/finite kontrolü başarısız.")
            loss = criterion(logits, labels)
            if not torch.isfinite(loss):
                raise ValueError("Loss NaN/Inf içeriyor.")
            if training:
                loss.backward()
                if any(p.grad is None or not torch.isfinite(p.grad).all() for p in model.parameters() if p.requires_grad):
                    raise ValueError("Train gradient NaN/Inf veya eksik.")
                optimizer.step()
            # Weighted CE mean'in doğru epoch paydası: örnek sayısı değil weight toplamı.
            weight_sum = float(criterion.weight[labels].sum()) if criterion.weight is not None else len(labels)
            numerator += float(loss.detach()) * weight_sum
            denominator += weight_sum
            targets.extend(labels.cpu().tolist())
            predictions.extend(logits.detach().argmax(1).cpu().tolist())
            if index == 1 or index % 25 == 0 or index == len(loader):
                progress(f"{name}: batch {index}/{len(loader)}, örnek {len(targets)}, süre {time.monotonic()-start:.1f}s")
    if len(targets) != len(loader.dataset) or denominator <= 0:
        raise ValueError("Epoch örnek sayısı/payda eksik; sample atlanmış olabilir.")
    result = classification_metrics(targets, predictions)
    result["loss"] = numerator / denominator
    result["samples"] = len(targets)
    result["seconds"] = time.monotonic() - start
    return result


def save_confusion(metrics, prefix, title):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    prefix = Path(prefix)
    write_json(prefix.with_suffix(".json"), {"class_order": list(EMOTION_CLASSES),
        "rows": "true", "columns": "predicted", "counts": metrics["confusion_matrix"]})
    matrix = metrics["confusion_matrix"]
    fig, ax = plt.subplots(figsize=(9, 8))
    image = ax.imshow(matrix, cmap="Blues")
    fig.colorbar(image, ax=ax, label="Sample count")
    ax.set(xticks=range(len(EMOTION_CLASSES)), yticks=range(len(EMOTION_CLASSES)),
           xticklabels=EMOTION_CLASSES, yticklabels=EMOTION_CLASSES,
           xlabel="Predicted class", ylabel="True class", title=title)
    plt.setp(ax.get_xticklabels(), rotation=35, ha="right")
    threshold = max(max(row) for row in matrix) / 2
    for i, row in enumerate(matrix):
        for j, value in enumerate(row):
            ax.text(j, i, str(value), ha="center", va="center", color="white" if value > threshold else "black")
    fig.tight_layout()
    fig.savefig(prefix.with_suffix(".png"), dpi=180)
    plt.close(fig)


def environment(device):
    return {"torch": str(torch.__version__), "torchvision": str(torchvision.__version__),
        "cuda_available": torch.cuda.is_available(), "device": str(device),
        "gpu_name": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
        "gpu_vram_bytes": torch.cuda.get_device_properties(0).total_memory if torch.cuda.is_available() else None,
        "amp": False}


def run_training(root, manifest, output, audit_path, config: A22Config, *, progress=print, resume=False):
    root, manifest, output = Path(root).resolve(), Path(manifest).resolve(), Path(output).resolve()
    if output.is_relative_to(root) or (output.exists() and not resume):
        raise ValueError("Training output dataset dışında yeni bir klasör olmalı; mevcut deneyin üstüne yazılmaz.")
    previous_snapshot = None
    if resume:
        if not output.is_dir() or (output / "test_evaluation_started.json").exists() or (output / "result.json").exists():
            raise ValueError("Resume yalnız test henüz başlamamış, kesilen bir eğitimde yapılabilir.")
        previous_snapshot = json.loads((output / "config.json").read_text(encoding="utf-8"))
        recorded = A22Config(**previous_snapshot["training"])
        requested = asdict(config)
        requested["batch_size"] = previous_snapshot["effective_batch_size"]
        if requested != asdict(recorded):
            raise ValueError("Resume sırasında deney ayarları değiştirilemez.")
        config = recorded
    seed_everything(config.seed)
    torch.set_num_threads(config.cpu_threads)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    env = environment(device)
    progress(json.dumps(env, ensure_ascii=False))
    before = image_sha256(manifest)
    annotation = root / "Annotations" / "Annotations.mat"
    annotation_before = image_sha256(annotation)
    if previous_snapshot is not None and (previous_snapshot["manifest_sha256"] != before or
            previous_snapshot["annotation_sha256"] != annotation_before or previous_snapshot["environment"] != env):
        raise ValueError("Resume girdileri veya çalışma ortamı değişmiş.")
    records = load_clean_manifest(root, manifest)  # Test metadata yalnız izolasyon sanity'si; loader yok.
    counts = {split: sum(r.split == split for r in records) for split in ("train", "val", "test")}
    if counts != {"train": 6366, "val": 2106, "test": 3771}:
        raise ValueError(f"A22 sabit clean dataset sayımları uyuşmuyor: {counts}")
    audit = json.loads(Path(audit_path).read_text(encoding="utf-8"))
    if audit["manifest_sha256"] != before or audit["audit"]["invalid_bbox"] or audit["audit"]["cross_split_hash_groups"]:
        raise ValueError("A20 doğrulanmış audit/manifest sözleşmesi uyuşmuyor.")
    for row in records:
        if row.image_size is None or math.floor(row.bbox[2]) <= math.ceil(row.bbox[0]) or math.floor(row.bbox[3]) <= math.ceil(row.bbox[1]):
            raise ValueError("Clean bbox geçerli person pixel crop üretmiyor.")
    train_dataset = CleanManifestDataset(root, manifest, "train", _records=records)
    val_dataset = CleanManifestDataset(root, manifest, "val", _records=records)
    output.mkdir(parents=True, exist_ok=resume)
    # İndirilen ImageNet cache'i epoch checkpoint'i değildir ve Git tarafından ignore edilir.
    torch.hub.set_dir(str(output.parent / "pretrained"))
    progress("Resmi torchvision ImageNet ağırlıkları yükleniyor; random fallback yok.")
    model = make_model(config)  # Download hatası doğrudan dışarı çıkar.
    provenance = verify_pretrained(model)
    if any(p.requires_grad for p in model.backbone.parameters()):
        raise ValueError("A22 backbone frozen değil.")
    backbone_before = {k: v.detach().cpu().clone() for k, v in model.backbone.state_dict().items()}
    model.to(device)
    criterion = make_loss(config, train_dataset.class_counts).to(device=device, dtype=torch.float32)
    requested_batch = config.batch_size
    if device.type == "cuda" and not resume:
        # Batch probe optimizer adımı yapmaz. RNG durumu korunur; dataset azaltılmaz.
        states = (random.getstate(), np.random.get_state(), torch.get_rng_state(), torch.cuda.get_rng_state_all())
        try:
            try:
                probe = next(iter(make_split_loader(train_dataset, config, "train")))
                probe_loss = criterion(model(probe["person"].to(device)), probe["label"].to(device))
                probe_loss.backward()
                del probe_loss, probe
            except torch.cuda.OutOfMemoryError:
                if config.batch_size != 32:
                    raise
                config = replace(config, batch_size=16)
                progress("CUDA batch probe OOM: batch 32 → 16; örnek sayıları değişmedi.")
            model.zero_grad(set_to_none=True)
            torch.cuda.empty_cache()
        finally:
            random.setstate(states[0])
            np.random.set_state(states[1])
            torch.set_rng_state(states[2])
            torch.cuda.set_rng_state_all(states[3])
    snapshot = {"experiment": config.experiment_name, "training": asdict(config), "environment": env,
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "normalization": asdict(GoruntuAyarlari()), "optimizer": "AdamW",
        "trainable_parameters": sum(p.numel() for p in model.parameters() if p.requires_grad),
        "requested_batch_size": requested_batch, "effective_batch_size": config.batch_size,
        "dataset_root": str(root), "manifest": str(manifest), "manifest_sha256": before,
        "annotation_sha256": annotation_before, "counts": counts, "class_names": list(EMOTION_CLASSES),
        "train_class_counts": train_dataset.class_counts, "class_weights": criterion.weight.cpu().tolist(),
        "pretrained": provenance, "test_policy": "no test loader until best validation checkpoint is selected"}
    if previous_snapshot is None:
        write_json(output / "config.json", snapshot)
    else:
        snapshot = previous_snapshot
    train_loader = make_split_loader(train_dataset, config, "train")
    val_loader = make_split_loader(val_dataset, config, "val")
    optimizer = make_optimizer(model, config)
    selection = BestValidation(config.patience, config.min_delta)
    history, best_epoch, best_train = [], None, None
    first_epoch = 1
    if resume:
        payload = load_checkpoint(output / "best_model.pt", model, device)
        selection, history = restore_training_state(payload, optimizer, train_loader, val_loader)
        best_epoch, best_train = payload["epoch"], history[-1]["train"]
        first_epoch = best_epoch + 1
        # Best'ten sonraki kesilmiş/bad epoch'lar aynı RNG ile yeniden oynatılır.
        write_json(output / "history.json", history)
        progress(f"Tam optimizer/RNG resume: best epoch {best_epoch}; sıradaki epoch {first_epoch}.")
    progress(f"Training başlıyor: batch={config.batch_size}, train={len(train_dataset)}, val={len(val_dataset)}")
    start = time.monotonic()
    last_epoch = first_epoch - 1 if selection.bad_epochs >= config.patience else config.epochs
    for epoch in range(first_epoch, last_epoch + 1):
        train = run_epoch(model, train_loader, criterion, device, optimizer=optimizer, progress=progress, name=f"epoch {epoch} train")
        val = run_epoch(model, val_loader, criterion, device, progress=progress, name=f"epoch {epoch} val")
        is_best, stop = selection.update(val["macro_f1"])
        if is_best:
            best_epoch, best_train = epoch, train
        row = {"epoch": epoch, "train_loss": train["loss"], "train_macro_f1": train["macro_f1"],
               "val_loss": val["loss"], "val_macro_f1": val["macro_f1"],
               "val_balanced_accuracy": val["balanced_accuracy"], "val_accuracy": val["accuracy"],
               "train": train, "val": val, "best_checkpoint_updated": is_best, "patience_used": selection.bad_epochs}
        history.append(row)
        if is_best:
            save_checkpoint(output / "best_model.pt", model, epoch, val["macro_f1"], snapshot,
                training_state=capture_training_state(optimizer, selection, history, train_loader, val_loader))
        write_json(output / "history.json", history)
        progress(f"Epoch {epoch}: train F1={train['macro_f1']:.6f}, val F1={val['macro_f1']:.6f}, best={selection.best:.6f}, patience={selection.bad_epochs}/{config.patience}")
        assert_finite_state(model)
        if stop:
            progress("Validation Macro-F1 early stopping tetiklendi.")
            break
    payload = load_checkpoint(output / "best_model.pt", model, device)
    if payload["epoch"] != best_epoch:
        raise ValueError("Yüklenen checkpoint best epoch ile uyuşmuyor.")
    if any(not torch.equal(v.cpu(), backbone_before[k]) for k, v in model.backbone.state_dict().items()):
        raise ValueError("Frozen backbone/BatchNorm training sırasında değişmiş.")
    final_val = run_epoch(model, val_loader, criterion, device, progress=progress, name="best validation")
    if abs(final_val["macro_f1"] - payload["validation_macro_f1"]) > 1e-12:
        raise ValueError("Checkpoint validation skoru tekrar üretilemedi.")
    # Model ve epoch seçimi bitti. Test loader ilk kez burada oluşturulur.
    marker = output / "test_evaluation_started.json"
    with marker.open("x", encoding="utf-8") as stream:
        json.dump({"best_epoch": best_epoch, "started_at": datetime.now(timezone.utc).isoformat()}, stream)
    progress("Best checkpoint kilitlendi; test loader ilk kez oluşturuluyor, tek final evaluation.")
    test_dataset = CleanManifestDataset(root, manifest, "test", _records=records)
    test = run_epoch(model, make_split_loader(test_dataset, config, "test"), criterion, device, progress=progress, name="final test ONCE")
    write_json(output / "final_validation.json", final_val)
    write_json(output / "final_test.json", test)
    save_confusion(final_val, output / "validation_confusion", "A22 - Best validation confusion matrix")
    save_confusion(test, output / "test_confusion", "A22 - Final test confusion matrix")
    unchanged = image_sha256(manifest) == before and image_sha256(annotation) == annotation_before
    if not unchanged:
        raise ValueError("Manifest/orijinal annotation değişmiş.")
    result = {"experiment": config.experiment_name, "environment": env, "counts": counts,
        "batch_size": config.batch_size, "epochs_completed": len(history), "best_epoch": best_epoch,
        "early_stopped": len(history) < config.epochs, "best_validation": final_val, "final_test": test,
        "best_epoch_train_macro_f1": best_train["macro_f1"],
        "train_val_macro_f1_gap": best_train["macro_f1"] - final_val["macro_f1"],
        "majority_baseline": A20_MAJORITY_BASELINE,
        "delta_vs_majority": {k: test[k] - A20_MAJORITY_BASELINE[k] for k in ("accuracy", "macro_f1", "balanced_accuracy")},
        "elapsed_seconds": time.monotonic() - start, "backbone_unchanged": True,
        "resumed_from_epoch": first_epoch - 1,
        "inputs_unchanged": unchanged, "nan_inf_found": False, "test_evaluations": 1,
        "test_used_for_tuning": False, "checkpoint": str(output / "best_model.pt")}
    write_json(output / "result.json", result)
    progress(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="A22 ilk gerçek person-only baseline eğitimi.")
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--audit", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--resume", action="store_true", help="Test başlamadan önce best checkpoint optimizer/RNG durumundan devam")
    args = parser.parse_args(argv)
    config = A22Config(**json.loads(args.config.read_text(encoding="utf-8")))
    def log(message):
        print(message, flush=True)
        if args.output_dir.is_dir():
            with (args.output_dir / "progress.log").open("a", encoding="utf-8") as stream:
                stream.write(str(message) + "\n")
    run_training(args.root, args.manifest, args.output_dir, args.audit, config, progress=log, resume=args.resume)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
