"""Sabit sınıf sıralı, sklearn gerektirmeyen değerlendirme hesapları."""
import torch

from .emotions import EMOTION_CLASSES

A20_MAJORITY_BASELINE = {"accuracy": 0.815168390347388, "macro_f1": 0.12831054993217156,
                         "balanced_accuracy": 0.14285714285714285, "predicted_class": "joy"}


def classification_metrics(labels, predictions, *, classes=EMOTION_CLASSES):
    labels, predictions = torch.as_tensor(labels), torch.as_tensor(predictions)
    integer_types = (torch.int8, torch.int16, torch.int32, torch.int64, torch.uint8)
    if labels.ndim != 1 or predictions.shape != labels.shape or not labels.numel() or labels.dtype not in integer_types or predictions.dtype not in integer_types:
        raise ValueError("Metrikler eşit uzunlukta, boş olmayan iki integer etiket vektörü gerektirir.")
    k = len(classes)
    if ((labels < 0) | (labels >= k)).any() or ((predictions < 0) | (predictions >= k)).any():
        raise ValueError(f"Metrik sınıf indeksleri 0–{k - 1} olmalı.")
    labels, predictions = labels.cpu().long(), predictions.cpu().long()
    matrix = torch.bincount(k * labels + predictions, minlength=k * k).reshape(k, k)
    return confusion_metrics(matrix, classes)


def confusion_metrics(matrix, classes):
    tp = matrix.diag().double()
    support, predicted = matrix.sum(1), matrix.sum(0)
    precision = torch.where(predicted > 0, tp / predicted.clamp_min(1), 0)
    recall = torch.where(support > 0, tp / support.clamp_min(1), 0)
    f1 = torch.where(precision + recall > 0, 2 * precision * recall / (precision + recall).clamp_min(1e-15), 0)
    return {"class_order": list(classes), "confusion_matrix": matrix.tolist(),
        "accuracy": float(tp.sum() / support.sum()), "macro_f1": float(f1.mean()),
        "balanced_accuracy": float(recall[support > 0].mean()),
        "per_class": {c: {"precision": float(precision[i]), "recall": float(recall[i]),
                           "f1": float(f1[i]), "support": int(support[i])} for i, c in enumerate(classes)}}
