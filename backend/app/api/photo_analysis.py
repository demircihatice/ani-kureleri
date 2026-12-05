"""Optional, authenticated full-photo analysis. No storage or feedback writes."""
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.api.memories import User
from app.api.ml import Prediction

router = APIRouter(prefix="/v1/ml")
MAX_UPLOAD_BYTES = 10 * 1024 * 1024


class PersonResult(BaseModel):
    person_id: int
    bbox: tuple[int, int, int, int]
    detection_confidence: float = Field(ge=0, le=1)
    prediction: Prediction
    inference_ms: float = Field(ge=0)


class PhotoResult(BaseModel):
    status: Literal["no_person", "single_person", "multiple_people"]
    image_width: int = Field(gt=0)
    image_height: int = Field(gt=0)
    scene_analysis: Literal["pending", "not_requested"]
    detector_version: str
    people: list[PersonResult]
    detection_ms: float = Field(ge=0)
    inference_ms: float = Field(ge=0)


@router.post("/analyze-photo", response_model=PhotoResult)
async def analyze_photo(request: Request, user: User):
    analyzer = getattr(request.app.state, "photo_analysis", None)
    if analyzer is None:
        raise HTTPException(503, "Full photo analysis is not configured.")
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "Maximum image size is 10 MiB.")
        content.extend(chunk)
    if not content:
        raise HTTPException(422, "Image file is required.")
    try:
        return await run_in_threadpool(analyzer.analyze, bytes(content))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except RuntimeError:
        raise HTTPException(503, "Full photo analysis is temporarily unavailable.") from None
