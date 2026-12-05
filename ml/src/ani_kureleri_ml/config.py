from dataclasses import dataclass
import math


@dataclass(frozen=True)
class GoruntuAyarlari:
    input_size: int = 224
    resize_size: int = 256
    mean: tuple[float, float, float] = (0.485, 0.456, 0.406)
    std: tuple[float, float, float] = (0.229, 0.224, 0.225)

    def __post_init__(self):
        if self.input_size < 1 or self.resize_size < self.input_size:
            raise ValueError("Resize boyutu pozitif crop boyutundan küçük olamaz.")
        if len(self.mean) != 3 or len(self.std) != 3 or any(s <= 0 for s in self.std):
            raise ValueError("RGB normalizasyonu üç ortalama ve üç pozitif std gerektirir.")


@dataclass(frozen=True)
class TrainingConfig:
    seed: int = 42
    batch_size: int = 2
    num_workers: int = 0
    learning_rate: float = 0.001
    weight_decay: float = 0.0001
    epochs: int = 10
    image_size: int = 224
    model_mode: str = "person"
    class_weighting: str = "inverse_sqrt"
    freeze_backbone: bool = True
    pretrained: bool = False
    effective_number_beta: float = 0.999
    selection_metric: str = "val_macro_f1"

    def __post_init__(self):
        for field in ("seed", "batch_size", "num_workers", "epochs", "image_size"):
            value = getattr(self, field)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{field} tam sayı olmalı.")
        if not 0 <= self.seed < 2**32 or self.batch_size < 1 or self.num_workers < 0 or self.epochs < 1:
            raise ValueError("Seed/batch/worker/epoch ayarı geçersiz.")
        if self.image_size != GoruntuAyarlari().input_size:
            raise ValueError("A21 input sözleşmesi 224×224'tür.")
        if self.model_mode not in ("person", "person_context"):
            raise ValueError("Model mode person veya person_context olmalı.")
        if self.class_weighting not in ("none", "inverse", "inverse_sqrt", "effective_number"):
            raise ValueError("Class weighting seçimi geçersiz.")
        if not math.isfinite(self.learning_rate) or self.learning_rate <= 0 or not math.isfinite(self.weight_decay) or self.weight_decay < 0:
            raise ValueError("Learning rate/weight decay geçersiz.")
        if not 0 < self.effective_number_beta < 1:
            raise ValueError("Effective-number beta 0–1 arasında olmalı.")
        if not isinstance(self.freeze_backbone, bool) or not isinstance(self.pretrained, bool):
            raise ValueError("Freeze/pretrained boolean olmalı.")
        if self.selection_metric != "val_macro_f1":
            raise ValueError("Model seçimi yalnız validation Macro-F1 üzerinden yapılır.")
