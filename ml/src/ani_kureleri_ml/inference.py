"""A28 person-crop inference; no dataset or training entry points."""
from io import BytesIO
from pathlib import Path
from threading import Lock
import hashlib
import math
import warnings

from PIL import Image, UnidentifiedImageError
import torch

from .emotions import EMOTION_CLASSES
from .input_model import create_input_model
from .preprocessing import PersonContextTransform

A22_SHA256 = '67f11aa9ba6db9560417f9f0dcc35a3de363f092e855359581e076da59168bd0'
MAX_BYTES = 10 * 1024 * 1024


def decode_crop(content):
    if not content or len(content) > MAX_BYTES:
        raise ValueError('Empty or oversized image (maximum 10 MiB).')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(BytesIO(content)) as image:
                if image.width * image.height > 20_000_000:
                    raise ValueError('Image exceeds 20 megapixels.')
                image.load()
                return image.convert('RGB')
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError,
            Image.DecompressionBombWarning) as exc:
        raise ValueError('Unreadable image.') from exc


class PersonInference:
    def __init__(self, checkpoint, *, device='cpu'):
        self._load(checkpoint, device=device, digest=A22_SHA256, version='A22')

    def _load(self, checkpoint, *, device, digest, version):
        content = Path(checkpoint).read_bytes()
        if hashlib.sha256(content).hexdigest() != digest:
            raise ValueError(f'Checkpoint is not the pinned {version} model.')
        payload = torch.load(BytesIO(content), map_location='cpu', weights_only=True)
        if payload.get('class_names') != list(EMOTION_CLASSES) or payload.get('model_mode') != 'person':
            raise ValueError('Checkpoint class order or input contract mismatch.')
        self.model = create_input_model(mode='person', pretrained=False, freeze_backbone=True)
        self.model.load_state_dict(payload['model_state_dict'], strict=True)
        if any(not torch.isfinite(v).all() for v in self.model.state_dict().values()):
            raise ValueError('Nonfinite checkpoint.')
        self.device = torch.device(device)
        self.version = version
        self.model.to(self.device).eval().requires_grad_(False)
        self.transform = PersonContextTransform(training=False)
        self.lock = Lock()

    def predict(self, content, *, input_kind):
        if input_kind != 'person_crop':
            raise ValueError('Explicit person_crop input is required; full images are not supported.')
        return self.predict_rgb_crop(decode_crop(content))

    def predict_rgb_crop(self, image):
        """Classify an already verified RGB person crop from the local detector."""
        person, _ = self.transform(image, image)
        with self.lock, torch.inference_mode():
            logits = self.model(person.unsqueeze(0).to(self.device))
            if logits.shape != (1, 7) or not torch.isfinite(logits).all():
                raise ValueError('Invalid model output.')
            probabilities = logits.softmax(1)[0].cpu().tolist()
        if not all(math.isfinite(p) and 0 <= p <= 1 for p in probabilities) or abs(sum(probabilities)-1)>1e-5:
            raise ValueError('Invalid probability distribution.')
        index = max(range(7), key=probabilities.__getitem__)
        return {'emotion':EMOTION_CLASSES[index], 'confidence':probabilities[index],
                'probabilities':dict(zip(EMOTION_CLASSES,probabilities)), 'model_version':self.version}
