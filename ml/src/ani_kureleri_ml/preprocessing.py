from PIL import Image, ImageOps
from torchvision import transforms
from torchvision.transforms import InterpolationMode
import torch

from .config import GoruntuAyarlari


def rgb_hazirla(goruntu: Image.Image) -> Image.Image:
    """Telefon fotoğraflarındaki EXIF yönünü uygular; gri/RGBA görüntüyü RGB yapar."""
    return ImageOps.exif_transpose(goruntu).convert("RGB")


def validation_transform(ayar: GoruntuAyarlari = GoruntuAyarlari()) -> transforms.Compose:
    return transforms.Compose([
        transforms.Lambda(rgb_hazirla),
        transforms.Resize(ayar.resize_size, interpolation=InterpolationMode.BILINEAR, antialias=True),
        transforms.CenterCrop(ayar.input_size),
        transforms.ToTensor(),
        transforms.Normalize(ayar.mean, ayar.std),
    ])


def training_transform(ayar: GoruntuAyarlari = GoruntuAyarlari()) -> transforms.Compose:
    return transforms.Compose([
        transforms.Lambda(rgb_hazirla),
        transforms.RandomResizedCrop(ayar.input_size, scale=(0.8, 1.0), antialias=True),
        transforms.RandomHorizontalFlip(),
        transforms.RandomRotation(8),
        transforms.ColorJitter(brightness=0.1, contrast=0.1, saturation=0.1, hue=0.02),
        transforms.ToTensor(),
        transforms.Normalize(ayar.mean, ayar.std),
    ])


class PersonContextTransform:
    """A21: sahneyi/person crop'u kesmeden letterbox, hafif train augmentasyonu.

    Annotation eksenini korur; EXIF transpose uygulanmaz. Eski telefon görüntüsü
    preprocessing API'si değişmez, A21 loader'ı eski training_transform'u kullanmaz.
    """
    def __init__(self, *, training: bool, ayar: GoruntuAyarlari = GoruntuAyarlari()):
        self.training = training
        self.ayar = ayar
        self.jitter = transforms.ColorJitter(brightness=0.1, contrast=0.1, saturation=0.1, hue=0.01)
        self.normalize = transforms.Compose([transforms.ToTensor(), transforms.Normalize(ayar.mean, ayar.std)])

    def _prepare(self, image):
        fill = tuple(round(255 * m) for m in self.ayar.mean)
        return ImageOps.pad(image.convert("RGB"), (self.ayar.input_size, self.ayar.input_size),
                            method=Image.Resampling.BILINEAR, color=fill)

    def __call__(self, person, context):
        person, context = self._prepare(person), self._prepare(context)
        if self.training:
            # Aynı flip iki girdinin sol/sağ ilişkisini korur; renk jitter'ı bağımsızdır.
            if torch.rand(()).item() < 0.5:
                person, context = ImageOps.mirror(person), ImageOps.mirror(context)
            person, context = self.jitter(person), self.jitter(context)
        return self.normalize(person), self.normalize(context)
