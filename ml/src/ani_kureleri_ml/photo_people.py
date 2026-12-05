"""Face-assisted person deduplication for the local comparison pipeline."""
from dataclasses import dataclass

import numpy as np

from .face_prepare import inside
from .photo_analysis import box_iou


@dataclass(frozen=True)
class PhotoFace:
    bbox: tuple[float, float, float, float]
    landmarks: tuple[tuple[float, float], ...]
    score: float

    def fits(self, box):
        return center_inside(self.bbox, box) and inside(np.asarray(self.landmarks), box)


def center_inside(inner, outer):
    left, top, right, bottom = inner
    x, y = (left + right) / 2, (top + bottom) / 2
    return outer[0] <= x < outer[2] and outer[1] <= y < outer[3]


def mutually_overlapping(first, second):
    ax, ay, bx, by = first
    cx, cy, dx, dy = second
    shared = max(0, min(bx, dx) - max(ax, cx)) * max(0, min(by, dy) - max(ay, cy))
    largest = max((bx - ax) * (by - ay), (dx - cx) * (dy - cy))
    # A small box wholly inside a large one is not by itself evidence of a duplicate.
    return (2 * shared > largest and center_inside(first, second) and center_inside(second, first))


def associate_faces(boxes, observations):
    """Return kept box indices, suppressed-to-kept mapping, and per-person ownership."""
    representatives = []
    observed = [{} for _ in boxes]
    by_score = sorted(((index, face) for index, faces in enumerate(observations) for face in faces),
                      key=lambda item: -item[1].score)
    for index, face in by_score:
        overlaps = [box_iou(face.bbox, known.bbox) for known in representatives]
        key = max(range(len(overlaps)), key=overlaps.__getitem__) if overlaps else len(representatives)
        if not overlaps or overlaps[key] < .5:
            key = len(representatives)
            representatives.append(face)
        observed[index].setdefault(key, face)

    fits = [{j for j, face in enumerate(representatives)
             if observed[i].get(j, face).fits(box.xyxy)} for i, box in enumerate(boxes)]
    kept, suppressed = [], {}
    for index in sorted(range(len(boxes)), key=lambda i: (-boxes[i].score, i)):
        own = observed[index]
        duplicate = None
        if len(own) == 1:
            face_id, face = next(iter(own.items()))
            for other in kept:
                # Both crops must independently detect this face and contain its landmarks.
                if (set(observed[other]) == {face_id}
                        and fits[index] == fits[other] == {face_id}
                        and mutually_overlapping(boxes[index].xyxy, boxes[other].xyxy)
                        and all(f.fits(boxes[i].xyxy) for f in (face, observed[other][face_id])
                                for i in (index, other))):
                    duplicate = other
                    break
        if duplicate is None:
            kept.append(index)
        else:
            suppressed[index] = duplicate

    # A partially overlapping neighbor without all landmarks cannot veto a clear owner.
    # Genuine competition and crops with multiple fully contained faces still abstain.
    ownership = {}
    for index in kept:
        possible = fits[index]
        if len(possible) == 1:
            key, = possible
            if key in observed[index] and not any(key in fits[other] for other in kept if other != index):
                ownership[index] = ("accepted", observed[index][key])
                continue
        ownership[index] = ("ambiguous_owner" if possible or observed[index] else "no_face", None)
    return sorted(kept), suppressed, ownership, representatives
