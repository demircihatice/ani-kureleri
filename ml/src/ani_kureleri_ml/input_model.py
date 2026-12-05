"""A21: person veya paylaşılan backbone ile person+context; yedi logits."""
import torch
from torch import nn
from torchvision.models import ResNet18_Weights, resnet18

from .emotions import EMOTION_CLASSES


class InputResNet18(nn.Module):
    def __init__(self, *, mode="person", weights=None, freeze_backbone=True):
        super().__init__()
        if mode not in ("person", "person_context"):
            raise ValueError("Model mode person/person_context olmalı.")
        self.mode, self.freeze_backbone = mode, freeze_backbone
        self.backbone = resnet18(weights=weights)
        features = self.backbone.fc.in_features
        self.backbone.fc = nn.Identity()
        for parameter in self.backbone.parameters():
            parameter.requires_grad_(not freeze_backbone)
        self.head = nn.Linear(features * (2 if mode == "person_context" else 1), len(EMOTION_CLASSES))
        self.train()

    def train(self, mode=True):
        super().train(mode)
        if self.freeze_backbone:
            self.backbone.eval()  # Frozen BN running statistics de sabit.
        return self

    def forward(self, person, context=None):
        if person.ndim != 4 or tuple(person.shape[1:]) != (3, 224, 224) or person.shape[0] < 1:
            raise ValueError("Person input [B,3,224,224] olmalı.")
        if self.mode == "person":
            return self.head(self.backbone(person))
        if context is None or context.shape != person.shape:
            raise ValueError("person_context modu person ile aynı boyutta context gerektirir.")
        # Tek backbone, tek forward; iki bağımsız ResNet ağırlığı tutulmaz.
        person_features, context_features = self.backbone(torch.cat((person, context), dim=0)).chunk(2)
        return self.head(torch.cat((person_features, context_features), dim=1))


def create_input_model(*, mode="person", pretrained=False, freeze_backbone=True):
    """pretrained=True açık opt-in; A21 smoke daima False çalışır, indirme yapmaz."""
    weights = ResNet18_Weights.IMAGENET1K_V1 if pretrained else None
    return InputResNet18(mode=mode, weights=weights, freeze_backbone=freeze_backbone)
