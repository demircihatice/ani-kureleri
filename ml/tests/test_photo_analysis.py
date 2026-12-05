from io import BytesIO
from types import SimpleNamespace

import numpy as np
from PIL import Image
import pytest

from ani_kureleri_ml.photo_analysis import PhotoAnalysis, PersonBox, decode_nanodet, detector_input


def fixture(exif=None):
    rgb = Image.new("RGB", (64, 48), "red")
    rgb.paste("blue", (32, 0, 64, 48))
    stream = BytesIO()
    rgb.save(stream, format="PNG", **({"exif": exif} if exif else {}))
    return stream.getvalue()


@pytest.mark.parametrize("detections,status,expected", [
    ([], "no_person", []),
    ([PersonBox((-4, 3, 23, 30), .9)], "single_person", [[0, 3, 23, 30]]),
    ([PersonBox((38, 4, 90, 33), .91), PersonBox((1, 3, 25, 35), .9),
      PersonBox((2, 4, 24, 34), .7), PersonBox((5, 0, 4, 6), .8),
      PersonBox((0, 0, 40, 40), float("nan")), PersonBox((1, 1, 40, 40), .15),
      PersonBox((30, 0, 31, 40), .95)], "multiple_people", [[1, 3, 25, 35], [38, 4, 64, 33]]),
])
def test_only_valid_individual_boxes_reach_a22(detections, status, expected):
    sizes = []
    def predict(image):
        sizes.append((image.size, image.getpixel((0, 0))))
        return {"model_version": "A22"}
    analyzer = PhotoAnalysis(SimpleNamespace(detect=lambda _: detections),
                             SimpleNamespace(predict_rgb_crop=predict))
    result = analyzer.analyze(fixture())
    assert result["status"] == status
    assert result["scene_analysis"] == ("not_requested" if expected else "pending")
    assert [person["bbox"] for person in result["people"]] == expected
    assert [person["person_id"] for person in result["people"]] == list(range(1, len(expected)+1))
    assert len(sizes) == len(expected)
    if len(sizes) == 2:
        assert sizes == [((24,32),(255,0,0)), ((26,29),(0,0,255))]


def test_exif_orientation_coordinates_and_unreadable_input():
    orientation = Image.Exif()
    orientation[274] = 6
    service = PhotoAnalysis(SimpleNamespace(detect=lambda _: []), None)
    result = service.analyze(fixture(orientation))
    assert (result["image_width"], result["image_height"]) == (48, 64)
    with pytest.raises(ValueError):
        service.analyze(b"not an image")


def test_decoder_filters_nonperson_and_inverts_letterbox():
    blob, geometry = detector_input(Image.new("RGB",(416,208)))
    assert blob.shape == (1,3,416,416) and geometry == (0,104,1,1)
    outputs = []
    for side in (52,26,13):
        confidence = np.zeros((1, side**2, 80), dtype=np.float32)
        distances = np.zeros((1, side**2, 32), dtype=np.float32)
        if side == 52:
            confidence[0, 20*side+10, 0] = .8
            confidence[0, 20*side+11, 1] = .9
        outputs.extend((confidence, distances))
    box, = decode_nanodet(outputs, geometry)
    assert box.xyxy == pytest.approx((55.5,31.5,111.5,87.5))
    assert box.score == pytest.approx(.8)
