from types import SimpleNamespace

import httpx
import pytest

from app.api.photo_analysis import MAX_UPLOAD_BYTES
from app.core.auth import get_current_user
from app.core.config import Ayarlar
from app.main import create_app


@pytest.mark.asyncio
async def test_optional_authenticated_full_photo_route():
    app = create_app(Ayarlar(_env_file=None, supabase_url="https://test.supabase.co"))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        path = "/v1/ml/analyze-photo"
        assert (await client.post(path, content=b"image")).status_code == 401
        app.dependency_overrides[get_current_user] = lambda: object()
        assert (await client.post(path, content=b"image")).status_code == 503
        def analyze(content):
            assert content == b"image"
            return {"status":"no_person","image_width":2,"image_height":3,"scene_analysis":"pending",
                    "detector_version":"fixture","people":[],"detection_ms":1,"inference_ms":0}
        app.state.photo_analysis = SimpleNamespace(analyze=analyze)
        assert (await client.post(path, content=b"")).status_code == 422
        assert (await client.post(path, content=b"X"*(MAX_UPLOAD_BYTES+1))).status_code == 413
        response = await client.post(path, content=b"image", headers={"Content-Type":"image/png"})
        assert response.status_code == 200
        assert response.json()["status"] == "no_person" and response.json()["people"] == []
