from contextlib import asynccontextmanager
import logging

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import analysis, db_check, emotions, health, me, memories, ml, photo_analysis, support
from app.core.auth import JwtDogrulayici
from app.core.config import Ayarlar
from app.db.session import OturumYonetici

logger = logging.getLogger(__name__)


def create_app(ayarlar: Ayarlar | None = None) -> FastAPI:
    ayarlar = ayarlar or Ayarlar()

    @asynccontextmanager
    async def lifespan(uygulama: FastAPI):
        uygulama.state.person_inference = None
        uygulama.state.photo_analysis = None
        if ayarlar.ml_enabled:
            from ani_kureleri_ml.inference import PersonInference
            from starlette.concurrency import run_in_threadpool
            uygulama.state.person_inference = await run_in_threadpool(PersonInference, ayarlar.ml_checkpoint)
            if ayarlar.ml_photo_detector:
                from ani_kureleri_ml.photo_analysis import NanoDetPeople, PhotoAnalysis
                try:
                    detector = await run_in_threadpool(NanoDetPeople, ayarlar.ml_photo_detector)
                except (ImportError, OSError, RuntimeError, ValueError):
                    logger.exception('Full photo detector could not be loaded')
                else:
                    uygulama.state.photo_analysis = PhotoAnalysis(detector, uygulama.state.person_inference)
        async with httpx.AsyncClient(timeout=5, follow_redirects=False) as istemci:
            uygulama.state.jwt_dogrulayici = JwtDogrulayici(ayarlar, istemci)
            uygulama.state.db = OturumYonetici(ayarlar) if ayarlar.database_runtime_url else None
            try:
                yield
            finally:
                if uygulama.state.db is not None:
                    await uygulama.state.db.kapat()

    uygulama = FastAPI(title='Anı Küreleri API', lifespan=lifespan,
                       docs_url=None, redoc_url=None, openapi_url=None)
    uygulama.state.ayarlar = ayarlar
    uygulama.add_middleware(
        CORSMiddleware, allow_origins=ayarlar.cors_origins,
        allow_methods=['GET','POST','PATCH','DELETE'], allow_headers=['Authorization','Content-Type','X-Input-Kind'], allow_credentials=False,
    )
    uygulama.include_router(health.router)
    uygulama.include_router(me.router)
    uygulama.include_router(emotions.router)
    uygulama.include_router(memories.router)
    uygulama.include_router(analysis.router)
    uygulama.include_router(ml.router)
    uygulama.include_router(photo_analysis.router)
    uygulama.include_router(support.router)
    if ayarlar.app_env in ('development','test') and ayarlar.analysis_simulation_enabled:
        uygulama.include_router(analysis.simulation_router)
    if ayarlar.db_check_enabled and ayarlar.app_env != 'production':
        uygulama.include_router(db_check.router)
    return uygulama


if __name__ == '__main__':
    ayarlar = Ayarlar()
    uvicorn.run(create_app(ayarlar), host=ayarlar.app_host, port=ayarlar.app_port,
                access_log=False)
