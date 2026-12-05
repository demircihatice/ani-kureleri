"""A21 eğitim girdisi yalnız A20 clean JSONL'den; raw MAT fallback'i yok."""
from collections import Counter
from dataclasses import dataclass
from io import BytesIO
import hashlib
import json
import math
from pathlib import Path
import re

from PIL import Image, UnidentifiedImageError
import torch
from torch.utils.data import Dataset

from .dataset import DatasetFormatError, DatasetNotReadyError, resolve_image_path
from .emotions import EMOTION_CLASSES, CLASS_TO_INDEX
from .emotic import parse_bbox
from .emotic_schema import parse_image_size
from .preprocessing import PersonContextTransform


@dataclass(frozen=True)
class CleanRecord:
    image_path: Path
    relative_path: str
    image_hash: str
    bbox: tuple
    label: str
    split: str
    source: str
    sample_id: str
    original_bbox: tuple | None = None
    image_size: tuple | None = None


def load_clean_manifest(root, manifest, *, splits=None) -> tuple[CleanRecord, ...]:
    if splits is not None and (not splits or not set(splits) <= {"train", "val", "test"}):
        raise DatasetFormatError("Manifest split filtresi geçersiz.")
    root, manifest = Path(root).resolve(), Path(manifest)
    if manifest.suffix.lower() != ".jsonl":
        raise DatasetFormatError("A21 yalnız clean .jsonl manifest kabul eder; raw MAT/JSON kullanılmaz.")
    if not root.is_dir() or not manifest.is_file():
        raise DatasetNotReadyError("Dataset kökü veya clean manifest bulunamadı.")
    rows, owners, identities, image_hashes = [], {}, set(), {}
    try:
        with manifest.open(encoding="utf-8") as stream:
            for index, line in enumerate(stream, 1):
                row = json.loads(line)
                if splits is not None:
                    if not isinstance(row, dict) or row.get("split") not in ("train", "val", "test"):
                        raise DatasetFormatError("Manifest split geçersiz.")
                    if row["split"] not in splits:
                        continue  # Do not resolve paths or parse excluded sample records.
                if not isinstance(row, dict) or row.get("label") not in EMOTION_CLASSES or row.get("split") not in ("train", "val", "test"):
                    raise DatasetFormatError(f"Manifest satır {index}: sınıf/split geçersiz.")
                path = resolve_image_path(root, row.get("image_path"))
                digest = row.get("image_hash")
                if not isinstance(digest, str) or re.fullmatch("[0-9a-f]{64}", digest) is None:
                    raise DatasetFormatError(f"Manifest satır {index}: SHA-256 gerekli.")
                if digest in owners and owners[digest] != row["split"]:
                    raise DatasetFormatError("Clean manifest splitler arası aynı görüntü hash'ini içeriyor.")
                if path in image_hashes and image_hashes[path] != digest:
                    raise DatasetFormatError("Aynı görüntü yolu farklı hash içeriyor.")
                image_hashes[path] = digest
                owners[digest] = row["split"]
                size = parse_image_size(row.get("image_size"))
                bbox = parse_bbox(row.get("cleaned_bbox", row.get("bbox")), size)
                if bbox != parse_bbox(row.get("bbox"), size):
                    raise DatasetFormatError("bbox ve cleaned_bbox uyuşmuyor.")
                original = row.get("original_bbox")
                if original is not None:
                    if not isinstance(original, list) or len(original) != 4 or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in original):
                        raise DatasetFormatError("original_bbox dört finite koordinat olmalı.")
                    original = tuple(original)
                relative = path.relative_to(root).as_posix()
                parts = path.relative_to(root).parts
                if len(parts) < 3 or parts[0] != "emotic" or row.get("source") != parts[1]:
                    raise DatasetFormatError("Manifest source görüntü yoluyla uyuşmuyor.")
                identity = row.get("sample_id", f"line:{index}")
                if not isinstance(identity, str) or not identity or (row["split"], identity) in identities:
                    raise DatasetFormatError("Clean manifest sample kimliği geçersiz/tekrarlı.")
                identities.add((row["split"], identity))
                rows.append(CleanRecord(path, relative, digest, bbox, row["label"], row["split"],
                    row["source"], identity, original, size))
    except (OSError, UnicodeError, json.JSONDecodeError) as hata:
        raise DatasetFormatError(f"Clean manifest okunamadı: {manifest}; {hata}") from hata
    if not rows:
        raise DatasetNotReadyError("Clean manifest boş.")
    return tuple(rows)


def load_person_context(record: CleanRecord):
    """BBox raw piksel ekseninde xyxy; kesirli sınırda içe yuvarlayarak crop yapar."""
    try:
        content = record.image_path.read_bytes()
        if hashlib.sha256(content).hexdigest() != record.image_hash:
            raise DatasetFormatError(f"Görüntü hash'i A20 manifestinden farklı: {record.relative_path}")
        with Image.open(BytesIO(content)) as image:
            image.load()
            if record.image_size is not None and image.size != record.image_size:
                raise DatasetFormatError(f"Görüntü boyutu değişmiş: {record.relative_path}")
            bbox = parse_bbox(record.bbox, image.size)
            context = image.convert("RGB")
        crop_bbox = (math.ceil(bbox[0]), math.ceil(bbox[1]), math.floor(bbox[2]), math.floor(bbox[3]))
        if crop_bbox[2] <= crop_bbox[0] or crop_bbox[3] <= crop_bbox[1]:
            raise DatasetFormatError(f"Person crop içinde tam piksel yok: {record.relative_path}")
        person = context.crop(crop_bbox)
        if person.mode != "RGB" or person.width <= 0 or person.height <= 0:
            raise DatasetFormatError(f"Person crop geçersiz: {record.relative_path}")
        return person, context, crop_bbox
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as hata:
        raise DatasetNotReadyError(f"A20 sonrası beklenmeyen görüntü hatası: {record.relative_path}; {hata}") from hata


class CleanManifestDataset(Dataset):
    def __init__(self, root, manifest, split, *, transform=None, _records=None):
        if split not in ("train", "val", "test"):
            raise DatasetFormatError("Dataset split train/val/test olmalı.")
        records = load_clean_manifest(root, manifest) if _records is None else _records
        self.records = tuple(row for row in records if row.split == split)
        if not self.records:
            raise DatasetNotReadyError(f"Clean manifestte {split} örneği yok.")
        self.split = split
        self.transform = transform if transform is not None else PersonContextTransform(training=split == "train")

    def __len__(self):
        return len(self.records)

    @property
    def class_counts(self):
        counts = Counter(r.label for r in self.records)
        return {c: counts[c] for c in EMOTION_CLASSES}

    def __getitem__(self, index):
        row = self.records[index]
        person, context, crop_bbox = load_person_context(row)
        person, context = self.transform(person, context)
        for tensor in (person, context):
            if not isinstance(tensor, torch.Tensor) or tensor.dtype != torch.float32 or tensor.shape != (3, 224, 224) or not torch.isfinite(tensor).all():
                raise DatasetFormatError(f"Person/context tensor sözleşmesi bozuk: {row.relative_path}")
        return {"person": person, "context": context, "label": CLASS_TO_INDEX[row.label],
            "bbox": torch.tensor(row.bbox, dtype=torch.float64),
            "cleaned_bbox": torch.tensor(row.bbox, dtype=torch.float64),
            "original_bbox": torch.tensor(row.original_bbox if row.original_bbox is not None else row.bbox, dtype=torch.float64),
            "has_original_bbox": row.original_bbox is not None, "crop_bbox": torch.tensor(crop_bbox),
            "image_path": row.relative_path, "image_hash": row.image_hash, "split": row.split,
            "source": row.source, "sample_id": row.sample_id}
