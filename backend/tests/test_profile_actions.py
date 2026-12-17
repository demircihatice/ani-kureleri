from uuid import uuid4

import httpx
import pytest

from app.core.auth import get_current_user
from app.api import me
from app.core.config import Ayarlar
from app.main import create_app
from app.schemas.account import AccountDeleteRequest
from app.schemas.auth import DogrulanmisKullanici


@pytest.mark.asyncio
async def test_destek_gercek_smtp_yoksa_sahte_basari_donmez():
    app = create_app(Ayarlar(_env_file=None, supabase_url='https://test.supabase.co'))
    app.dependency_overrides[get_current_user] = lambda: DogrulanmisKullanici(user_id=uuid4())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        response = await client.post('/v1/support/feedback', json={'category': 'Soru', 'message': 'Merhaba'})
    assert response.status_code == 503
    assert 'yapılandırılmadı' in response.json()['detail']


@pytest.mark.asyncio
async def test_hesap_silme_exact_onay_ve_servis_konfigrasyonu_ister():
    app = create_app(Ayarlar(_env_file=None, supabase_url='https://test.supabase.co'))
    app.dependency_overrides[get_current_user] = lambda: DogrulanmisKullanici(user_id=uuid4())
    with pytest.raises(ValueError):
        AccountDeleteRequest.model_validate({'confirmation': 'HESABI SİL'})
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        unavailable = await client.request('DELETE', '/v1/me', json={'confirmation': 'HESABIMI SİL'})
    assert unavailable.status_code == 503
    assert unavailable.json()['detail'] == 'Hesap silme şu anda kullanıma açık değil.'


def test_hesap_silme_acilirken_ortam_ve_izinli_uuid_kontrolu():
    with pytest.raises(ValueError, match='Test ortamında'):
        Ayarlar(_env_file=None, supabase_url='https://test.supabase.co', app_env='test',
                account_deletion_enabled=True, account_deletion_allowed_user_id=uuid4())
    with pytest.raises(ValueError, match='UUID'):
        Ayarlar(_env_file=None, supabase_url='https://test.supabase.co', app_env='development',
                account_deletion_enabled=True)


def _production(**changes):
    return Ayarlar(_env_file=None, **({
        'app_env': 'production',
        'supabase_url': 'https://test.supabase.co',
        'account_deletion_enabled': True,
        'account_deletion_allowed_user_id': uuid4(),
        'database_runtime_url': 'postgresql+asyncpg://app_runtime.test:fixture@localhost:5432/postgres',
        'supabase_secret_key': 'sb_secret_fixture',
    } | changes))


@pytest.mark.parametrize(('setting', 'expected'), [
    ('database_runtime_url', 'runtime DB'),
    ('supabase_secret_key', 'Supabase Secret'),
    ('account_deletion_allowed_user_id', 'UUID'),
])
def test_production_silme_tum_guvenlik_kosullarini_ister(setting, expected):
    with pytest.raises(ValueError, match=expected):
        _production(**{setting: None})
    assert _production(account_deletion_enabled=False, **{setting: None}).account_deletion_enabled is False


def test_render_kapali_silme_ile_runtime_secret_ve_resend_kabul_eder(monkeypatch):
    import render_entry

    ayarlar = _production(account_deletion_enabled=False, support_provider='resend',
                          resend_api_key='resend_fixture', support_from_email='onboarding@resend.dev',
                          support_to_email='support@example.invalid')
    monkeypatch.setattr(render_entry, 'Ayarlar', lambda **_: ayarlar)
    monkeypatch.setattr(render_entry, 'create_app', lambda settings: settings)
    assert render_entry.production_app() is ayarlar
    ayarlar.supabase_service_role_key = ayarlar.supabase_secret_key
    with pytest.raises(RuntimeError, match='production flags'):
        render_entry.production_app()


@pytest.mark.asyncio
@pytest.mark.parametrize(('identity', 'status'), [('none', 401), ('other', 403), ('allowed', 503)])
async def test_production_kimlik_kilidi_veritabani_oturumundan_once(identity, status):
    ayarlar = _production()
    app = create_app(ayarlar)
    if identity != 'none':
        uid = ayarlar.account_deletion_allowed_user_id if identity == 'allowed' else uuid4()
        app.dependency_overrides[get_current_user] = lambda: DogrulanmisKullanici(user_id=uid)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        result = await client.request('DELETE', '/v1/me', json={'confirmation': 'HESABIMI SİL'})
    assert result.status_code == status
    if identity == 'other':
        assert 'yetkilendirilmedi' in result.json()['detail']


@pytest.mark.asyncio
@pytest.mark.parametrize(('outcome', 'status', 'expected_calls'), [
    ('bad_confirmation', 422, []),
    ('schema_failure', 503, []),
    ('busy', 409, []),
    ('foreign_path', 503, []),
    ('storage_failure', 503, ['storage']),
    ('auth_failure', 503, ['storage', 'auth']),
    ('auth_timeout', 503, ['storage', 'auth']),
    ('success', 200, ['storage', 'auth']),
])
async def test_silme_dosya_ve_auth_guvenli_sira(monkeypatch, outcome, status, expected_calls):
    ayarlar = _production()
    uid = ayarlar.account_deletion_allowed_user_id
    calls = []
    real_client = httpx.AsyncClient

    class Db:
        async def scalar(self, sorgu, params):
            if 'pg_try_advisory' in str(sorgu):
                return outcome != 'busy'
            assert 'pg_constraint' in str(sorgu)
            return outcome != 'schema_failure'

        async def scalars(self, sorgu, params):
            assert 'storage.objects' in str(sorgu)
            assert params == {'uid': str(uid)}
            return self

        def all(self):
            return [f'{uid}/folder/0.jpg' if outcome != 'foreign_path' else 'another-user/folder/0.jpg']

    async def user_db(request, kullanici):
        assert kullanici.user_id == uid
        yield Db()

    def delete(request):
        assert request.method == 'DELETE'
        assert request.headers['apikey'] == 'sb_secret_fixture'
        assert 'authorization' not in request.headers
        path = request.url.path
        if path.startswith('/storage/'):
            calls.append('storage')
            assert path.endswith(f'/{uid}/folder/0.jpg')
            return httpx.Response(403 if outcome == 'storage_failure' else 200)
        calls.append('auth')
        assert path == f'/auth/v1/admin/users/{uid}'
        if outcome == 'auth_timeout':
            raise httpx.ReadTimeout('test')
        return httpx.Response(500 if outcome == 'auth_failure' else 204)

    monkeypatch.setattr(me, 'get_user_db_session', user_db)
    monkeypatch.setattr(me.httpx, 'AsyncClient',
                        lambda **opts: real_client(transport=httpx.MockTransport(delete), **opts))
    app = create_app(ayarlar)
    app.dependency_overrides[get_current_user] = lambda: DogrulanmisKullanici(user_id=uid)
    async with real_client(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        result = await client.request('DELETE', '/v1/me', json={
            'confirmation': 'wrong' if outcome == 'bad_confirmation' else 'HESABIMI SİL',
        })
    assert result.status_code == status, result.text
    assert calls == expected_calls
    assert (result.json().get('deleted') is True) == (status == 200)


def test_supabase_secret_key_new_format_precedes_legacy_and_headers_are_compatible():
    ayarlar = Ayarlar(
        _env_file=None,
        supabase_url='https://test.supabase.co',
        supabase_secret_key='sb_secret_test_only',
        supabase_service_role_key='legacy_test_only',
    )
    assert ayarlar.supabase_admin_key.get_secret_value() == 'sb_secret_test_only'
    assert ayarlar.supabase_admin_headers() == {'apikey': 'sb_secret_test_only'}


def test_supabase_secret_key_legacy_fallback_is_preserved():
    ayarlar = Ayarlar(
        _env_file=None,
        supabase_url='https://test.supabase.co',
        supabase_service_role_key='legacy_test_only',
    )
    assert ayarlar.supabase_admin_key.get_secret_value() == 'legacy_test_only'
    assert ayarlar.supabase_admin_headers()['apikey'] == 'legacy_test_only'


def test_supabase_secret_key_environment_variable_is_loaded(monkeypatch):
    monkeypatch.setenv('SUPABASE_SECRET_KEY', 'sb_secret_environment_only')
    ayarlar = Ayarlar(_env_file=None, supabase_url='https://test.supabase.co')
    assert ayarlar.supabase_admin_key.get_secret_value() == 'sb_secret_environment_only'
