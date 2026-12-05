import httpx
import pytest
from types import SimpleNamespace
from uuid import uuid4
from app.db.session import get_user_db_session
from app.main import create_app
from app.core.config import Ayarlar
from app.core.auth import get_current_user

@pytest.mark.asyncio
async def test_auth_crop_validation_and_response():
    app=create_app(Ayarlar(_env_file=None,supabase_url='https://test.supabase.co',cors_origins=['http://mobile.test']))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
        preflight=await client.options('/v1/ml/predict',headers={'Origin':'http://mobile.test',
            'Access-Control-Request-Method':'POST','Access-Control-Request-Headers':'authorization,content-type,x-input-kind'})
        assert preflight.status_code==200
        response=await client.post('/v1/ml/predict',content=b'file')
        assert response.status_code==401
        # Route only needs identity; authentication itself has its existing JWT tests.
        app.dependency_overrides[get_current_user]=lambda:object()
        assert (await client.post('/v1/ml/predict',content=b'file')).status_code==422
        assert (await client.post('/v1/ml/predict',headers={'X-Input-Kind':'person_crop'},content=b'')).status_code==422
        class Service:
            def predict(self,data,*,input_kind):
                if data==b'bad':raise ValueError()
                return {'emotion':'joy','confidence':1.,'probabilities':{k:float(k=='joy') for k in ('anger','shame','joy','disgust','sadness','surprise','fear')},'model_version':'A22'}
        app.state.person_inference=Service()
        headers={'X-Input-Kind':'person_crop'}
        assert (await client.post('/v1/ml/predict',headers=headers,content=b'bad')).status_code==422
        result=await client.post('/v1/ml/predict',headers=headers,content=b'crop')
        assert result.status_code==200 and result.json()['model_version']=='A22'

@pytest.mark.asyncio
async def test_image_ownership_and_feedback_keeps_prediction_separate():
    app=create_app(Ayarlar(_env_file=None,supabase_url='https://test.supabase.co'))
    app.dependency_overrides[get_current_user]=lambda:SimpleNamespace(user_id=uuid4())
    class Db:
        owned=False
        statements=[]
        async def scalar(self,query,params):return params['id'] if self.owned else None
        async def execute(self,query,params):self.statements.append(str(query))
    db=Db()
    async def session():yield db
    app.dependency_overrides[get_user_db_session]=session
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
        image_id=uuid4()
        assert (await client.post(f'/v1/images/{image_id}/prediction',content=b'anything')).status_code==404
        assert (await client.post(f'/v1/images/{image_id}/prediction-feedback',json={'emotion':'sadness'})).status_code==404
        db.owned=True
        assert (await client.post(f'/v1/images/{image_id}/prediction-feedback',json={'emotion':'sadness'})).status_code==201
        assert len(db.statements)==1 and 'INSERT INTO public.image_prediction_feedback' in db.statements[0]
        assert 'UPDATE' not in db.statements[0]
        assert (await client.post(f'/v1/images/{image_id}/prediction-feedback',json={'emotion':'alexithymia'})).status_code==422
