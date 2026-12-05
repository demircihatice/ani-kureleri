"""A21 yapılandırma, seed, loader ve loss; optimizer/epoch döngüsü içermez."""
import os
import random

import numpy as np
import torch
from torch import nn
from torch.utils.data import DataLoader

from .clean_dataset import CleanManifestDataset, load_clean_manifest
from .config import TrainingConfig
from .data_quality import weighting_candidates
from .emotions import EMOTION_CLASSES
from .input_model import create_input_model


def seed_everything(seed):
    os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
    torch.backends.cudnn.benchmark = False
    torch.backends.cudnn.deterministic = True
    torch.use_deterministic_algorithms(True)


def seed_worker(worker_id):
    # Top-level fonksiyon Windows spawn ile pickle edilebilir.
    seed = torch.initial_seed() % 2**32
    random.seed(seed)
    np.random.seed(seed)


def make_loaders(root, manifest, config: TrainingConfig):
    records = load_clean_manifest(root, manifest)
    loaders = {}
    for index, split in enumerate(("train", "val", "test")):
        dataset = CleanManifestDataset(root, manifest, split, _records=records)
        generator = torch.Generator().manual_seed(config.seed + index)
        loaders[split] = DataLoader(dataset, batch_size=config.batch_size,
            shuffle=split == "train", num_workers=config.num_workers, drop_last=False,
            worker_init_fn=seed_worker, generator=generator)
    return loaders


def make_loss(config: TrainingConfig, train_counts):
    if config.class_weighting == "none":
        return nn.CrossEntropyLoss()
    weights = weighting_candidates(train_counts, beta=config.effective_number_beta)[config.class_weighting]
    return nn.CrossEntropyLoss(weight=torch.tensor([weights[c] for c in EMOTION_CLASSES], dtype=torch.float32))


def make_model(config: TrainingConfig):
    return create_input_model(mode=config.model_mode, pretrained=config.pretrained,
                              freeze_backbone=config.freeze_backbone)
