"""A21 gerçek clean manifest: split başına bir batch; epoch/optimizer/checkpoint yok."""
import argparse
from dataclasses import asdict, replace
import json
from pathlib import Path

import torch

from .config import TrainingConfig
from .dataset_audit import image_sha256
from .metrics import A20_MAJORITY_BASELINE
from .training_protocol import make_loaders, make_loss, make_model, seed_everything


def tensor_summary(tensor):
    return {"shape": list(tensor.shape), "dtype": str(tensor.dtype),
            "min": float(tensor.min()), "max": float(tensor.max()),
            "all_finite": bool(torch.isfinite(tensor).all())}


def run_smoke(root, manifest, config: TrainingConfig):
    if config.pretrained:
        raise ValueError("A21 smoke pretrained=False gerektirir; ağırlık indirme/eğitim yapılmaz.")
    seed_everything(config.seed)
    torch.set_num_threads(2)
    manifest_before = image_sha256(manifest)
    annotation = Path(root) / "Annotations" / "Annotations.mat"
    annotation_before = image_sha256(annotation) if annotation.is_file() else None
    print("Clean manifest doğrulanıyor ve split loader'ları hazırlanıyor.", flush=True)
    loaders = make_loaders(root, manifest, config)
    batches, report = {}, {}
    for split, loader in loaders.items():
        batch = next(iter(loader))  # Her splitten yalnız tek batch.
        if set(batch["split"]) != {split}:
            raise ValueError("DataLoader split izolasyonu bozuk.")
        batches[split] = batch
        report[split] = {"dataset_samples": len(loader.dataset),
            "person": tensor_summary(batch["person"]), "context": tensor_summary(batch["context"]),
            "labels": batch["label"].tolist(), "label_dtype": str(batch["label"].dtype),
            "sample_ids": batch["sample_id"]}
        print(f"{split}: bir batch yüklendi; {tuple(batch['person'].shape)}", flush=True)
    train_counts = loaders["train"].dataset.class_counts
    criterion = make_loss(config, train_counts)
    model_results = {}
    batch = batches["train"]
    for mode in ("person", "person_context"):
        model = make_model(replace(config, model_mode=mode)).train()
        output = model(batch["person"], batch["context"])
        if output.shape != (len(batch["label"]), 7) or not torch.isfinite(output).all():
            raise ValueError("Model logits sözleşmesi bozuk.")
        loss = criterion(output, batch["label"])
        if not torch.isfinite(loss):
            raise ValueError("Smoke loss finite değil.")
        loss.backward()  # Aynı tek train batch; optimizer step yok.
        gradients = [p.grad for p in model.parameters() if p.requires_grad]
        if not gradients or not all(g is not None and torch.isfinite(g).all() for g in gradients):
            raise ValueError("Smoke gradient kontrolü başarısız.")
        model_results[mode] = {"output_shape": list(output.shape), "technical_smoke_loss": float(loss.detach()),
            "backward": "one train batch; finite gradients", "optimizer_steps": 0,
            "backbone_frozen": config.freeze_backbone}
        print(f"{mode}: forward/loss/backward başarılı; optimizer step=0.", flush=True)
        del model, output, loss
    if manifest_before != image_sha256(manifest) or (annotation_before is not None and annotation_before != image_sha256(annotation)):
        raise ValueError("Girdi dosyası çalışma sırasında değişti.")
    return {"config": asdict(config), "device": "cpu", "manifest_sha256": manifest_before,
        "annotation_sha256": annotation_before, "train_counts": train_counts,
        "class_order": list(train_counts), "class_weights": None if criterion.weight is None else criterion.weight.tolist(),
        "batches": report, "models": model_results, "a20_majority_reference": A20_MAJORITY_BASELINE,
        "training_started": False, "optimizer_steps": 0, "checkpoints_written": 0}


def main(argv=None):
    parser = argparse.ArgumentParser(description="A21 yalnız teknik smoke testi.")
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    root, output = args.root.resolve(), args.output.resolve()
    if output.is_relative_to(root) or output.exists():
        parser.error("Çıktı dataset dışında yeni bir dosya olmalı.")
    config = TrainingConfig(**json.loads(args.config.read_text(encoding="utf-8")))
    result = run_smoke(root, args.manifest, config)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
