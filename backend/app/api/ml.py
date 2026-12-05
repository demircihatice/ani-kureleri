"""Explicit person-crop upload; image-level immutable prediction + append-only feedback."""
import json
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from app.api.memories import Db, User

Emotion = Literal['anger','shame','joy','disgust','sadness','surprise','fear']
router = APIRouter(prefix='/v1')


class Prediction(BaseModel):
    emotion: Emotion
    confidence: float = Field(ge=0,le=1)
    probabilities: dict[Emotion,float]
    model_version: Literal['A22']


async def infer(request, input_kind):
    if input_kind != 'person_crop':
        raise HTTPException(422,'X-Input-Kind: person_crop is required.')
    content = bytearray()
    async for chunk in request.stream():
        content.extend(chunk)
        if len(content)>10*1024*1024:
            raise HTTPException(413,'Maximum image size is 10 MiB.')
    if not content:
        raise HTTPException(422,'Image file is required.')
    service = getattr(request.app.state,'person_inference',None)
    if service is None:
        raise HTTPException(503,'ML inference is not configured.')
    try:
        return await run_in_threadpool(service.predict,bytes(content),input_kind=input_kind)
    except ValueError:
        raise HTTPException(422,'Invalid person crop image.') from None


@router.post('/ml/predict',response_model=Prediction)
async def predict(request: Request,user: User,x_input_kind: Annotated[str | None,Header()]=None):
    return await infer(request,x_input_kind)


@router.post('/images/{image_id}/prediction',response_model=Prediction)
async def persist(image_id: UUID,request: Request,db: Db,user: User,
                  x_input_kind: Annotated[str | None,Header()]=None):
    # Explicit ownership check in addition to RLS, before expensive inference.
    owned=await db.scalar(text('SELECT i.id FROM public.memory_images i JOIN public.memories m ON m.id=i.memory_id WHERE i.id=:id AND m.user_id=:uid'),{'id':image_id,'uid':user.user_id})
    if owned is None: raise HTTPException(404,'Image not found.')
    prediction=await infer(request,x_input_kind)
    saved=await db.scalar(text('INSERT INTO public.image_predictions(image_id,prediction) VALUES(:id,CAST(:payload AS jsonb)) ON CONFLICT(image_id) DO NOTHING RETURNING image_id'),{'id':image_id,'payload':json.dumps(prediction)})
    if saved is None: raise HTTPException(409,'Image prediction already exists; use feedback to correct it.')
    return prediction


class Correction(BaseModel):
    model_config=ConfigDict(extra='forbid')
    emotion: Emotion


@router.get('/images/{image_id}/prediction')
async def saved_prediction(image_id: UUID,db: Db,user: User):
    row=(await db.execute(text('SELECT p.prediction,(SELECT f.emotion FROM public.image_prediction_feedback f WHERE f.image_id=p.image_id ORDER BY f.created_at DESC,f.id DESC LIMIT 1) AS corrected_emotion FROM public.image_predictions p JOIN public.memory_images i ON i.id=p.image_id JOIN public.memories m ON m.id=i.memory_id WHERE p.image_id=:id AND m.user_id=:uid'),{'id':image_id,'uid':user.user_id})).mappings().first()
    if row is None: raise HTTPException(404,'Prediction not found.')
    return dict(row)


@router.post('/images/{image_id}/prediction-feedback',status_code=201)
async def feedback(image_id: UUID,data: Correction,db: Db,user: User):
    found=await db.scalar(text('SELECT p.image_id FROM public.image_predictions p JOIN public.memory_images i ON i.id=p.image_id JOIN public.memories m ON m.id=i.memory_id WHERE p.image_id=:id AND m.user_id=:uid'),{'id':image_id,'uid':user.user_id})
    if found is None: raise HTTPException(404,'Prediction not found.')
    await db.execute(text('INSERT INTO public.image_prediction_feedback(image_id,emotion) VALUES(:id,:emotion)'),{'id':image_id,'emotion':data.emotion})
    return {'image_id':str(image_id),'emotion':data.emotion}
