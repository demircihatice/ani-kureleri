"""A20: yalnız türetilmiş veri için bbox, hash önceliği ve istatistikler.

A19 parser'ının sıkı kabul politikasını değiştirmez; eğitim bileşeni içermez.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
import math

from .dataset import DatasetFormatError
from .emotions import EMOTION_CLASSES
from .emotic_schema import vector

SPLITS = ("train", "val", "test")
BBOX_REASONS = ("out_of_bounds_only", "negative_coordinate", "zero_width", "zero_height",
                "reversed_x", "reversed_y", "non_finite", "no_image_intersection", "other")


@dataclass(frozen=True)
class BBoxQuality:
    original: tuple | None
    cleaned: tuple | None
    reasons: tuple[str, ...]

    @property
    def recoverable(self):
        return bool(self.reasons) and self.cleaned is not None


def classify_bbox(value, size) -> BBoxQuality:
    """Finite, pozitif alanlı ve görüntüyle kesişen kutuyu yalnız metadata'da kırpar.

    reasons çakışabilir; raporda ilk neden ayrıca tekil ana kategori olarak sayılır.
    """
    width, height = size
    if not all(math.isfinite(v) and v > 0 for v in size):
        raise DatasetFormatError("BBox için pozitif görüntü boyutu gerekli.")
    try:
        values = vector(value, "bbox")
    except DatasetFormatError:
        return BBoxQuality(None, None, ("other",))
    if len(values) != 4 or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in values):
        return BBoxQuality(None, None, ("other",))
    original = tuple(values)
    if not all(math.isfinite(v) for v in original):
        return BBoxQuality(original, None, ("non_finite",))
    x1, y1, x2, y2 = original
    reasons = []
    if min(original) < 0:
        reasons.append("negative_coordinate")
    for condition, reason in ((x1 == x2, "zero_width"), (y1 == y2, "zero_height"),
                              (x2 < x1, "reversed_x"), (y2 < y1, "reversed_y")):
        if condition:
            reasons.append(reason)
    clipped = (max(0, x1), max(0, y1), min(width, x2), min(height, y2))
    intersects = clipped[2] > clipped[0] and clipped[3] > clipped[1]
    if x2 > x1 and y2 > y1 and not intersects:
        reasons.append("no_image_intersection")
    if not reasons and (x2 > width or y2 > height):
        reasons.append("out_of_bounds_only")
    valid_geometry = x2 > x1 and y2 > y1 and intersects
    return BBoxQuality(original, clipped if valid_geometry else None, tuple(reasons))


def preferred_splits(rows):
    """Etiketi/bbox'ı uygun olmasa bile üst split tüm görüntü hash'ini rezerve eder."""
    result = {}
    for row in rows:
        split, digest = row["split"], row["image_hash"]
        if split not in SPLITS:
            raise DatasetFormatError("Bilinmeyen split.")
        if digest not in result or SPLITS.index(split) > SPLITS.index(result[digest]):
            result[digest] = split
    return result


def clean_rows(rows):
    """Kişiyi taşımaz; alt öncelikli görüntünün bütün kişi kayıtlarını dışlar."""
    owners = preferred_splits(rows)
    cleaned, excluded = [], Counter()
    for row in rows:
        if owners[row["image_hash"]] != row["split"]:
            excluded["lower_priority_split"] += 1
        elif row["cleaned_bbox"] is None:
            excluded["unrecoverable_bbox"] += 1
        elif len(row["targets"]) != 1:
            excluded["multilabel" if row["targets"] else "zero_target"] += 1
        else:
            cleaned.append({k: v for k, v in row.items() if k != "targets"} |
                           {"label": row["targets"][0], "bbox": row["cleaned_bbox"]})
    return cleaned, dict(excluded)


def duplicate_analysis(rows):
    """Sayılar cross-split hash gruplarıdır; aynı/farklı bayrakları çakışabilir."""
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["image_hash"]].append(row)
    groups, counts = [], Counter()
    duplicate_count = 0
    for digest, people in sorted(grouped.items()):
        occurrences = {(p["image_path"], p["split"]) for p in people}
        if len(occurrences) > 1:
            duplicate_count += 1
        splits = sorted({p["split"] for p in people}, key=SPLITS.index)
        if len(splits) < 2:
            continue
        flags = dict.fromkeys(("same_bbox", "different_bbox", "same_label", "different_label",
                               "same_path", "different_path"), False)
        for i, a in enumerate(people):
            for b in people[i + 1:]:
                if a["split"] == b["split"]:
                    continue
                for field, same, different in (("original_bbox", "same_bbox", "different_bbox"),
                        ("targets", "same_label", "different_label"), ("image_path", "same_path", "different_path")):
                    flags[same if a[field] == b[field] else different] = True
        counts["-".join(splits)] += 1
        counts.update(k for k, value in flags.items() if value)
        groups.append({"image_hash": digest, "splits": splits, "flags": flags, "people": people})
    return {"duplicate_groups": duplicate_count, "cross_split_groups": len(groups),
            "counts": dict(counts)}, groups


def class_statistics(rows):
    counts = {c: dict.fromkeys(SPLITS, 0) for c in EMOTION_CLASSES}
    for row in rows:
        counts[row["label"]][row["split"]] += 1
    for c in counts:
        counts[c]["total"] = sum(counts[c].values())
    return counts


def weighting_candidates(train_counts, *, beta=0.999):
    """Sınıflar üzerinde aritmetik ortalaması 1 olan üç aday; uygulanmaz."""
    if not 0 < beta < 1 or any(train_counts[c] <= 0 for c in EMOTION_CLASSES):
        raise DatasetFormatError("Ağırlık için tüm sınıflarda pozitif train sayısı ve 0<beta<1 gerekli.")
    raw = {
        "inverse": {c: 1 / train_counts[c] for c in EMOTION_CLASSES},
        "inverse_sqrt": {c: 1 / math.sqrt(train_counts[c]) for c in EMOTION_CLASSES},
        "effective_number": {c: (1 - beta) / -math.expm1(train_counts[c] * math.log(beta)) for c in EMOTION_CLASSES},
    }
    return {name: {c: v * len(EMOTION_CLASSES) / sum(weights.values()) for c, v in weights.items()}
            for name, weights in raw.items()}


def majority_baseline(train_counts, test_counts):
    """Sınıf train üzerinden seçilir; yedi sabit sınıfın test metrikleri analitiktir."""
    if sum(train_counts.values()) == 0 or any(test_counts[c] <= 0 for c in EMOTION_CLASSES):
        raise DatasetFormatError("Majority baseline için train ve yedi test sınıfı dolu olmalı.")
    majority = max(EMOTION_CLASSES, key=lambda c: train_counts[c])
    p = test_counts[majority] / sum(test_counts.values())
    return {"predicted_class": majority, "accuracy": p,
            "macro_f1": (2 * p / (1 + p)) / len(EMOTION_CLASSES),
            "balanced_accuracy": 1 / len(EMOTION_CLASSES) if test_counts[majority] else 0,
            "trained_model": False}
