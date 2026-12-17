import asyncio
from contextlib import asynccontextmanager
from typing import Annotated
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.db.session import get_user_db_session
from app.schemas.account import AccountDeleteRequest, AccountDeleteResult
from app.schemas.auth import DogrulanmisKullanici

router = APIRouter()


User = Annotated[DogrulanmisKullanici, Depends(get_current_user)]


@router.get('/v1/me', response_model=DogrulanmisKullanici, response_model_exclude_none=True)
async def me(kullanici: User):
    return kullanici


async def _silme_oturumu(request: Request, kullanici: User):
    ayarlar = request.app.state.ayarlar
    if not ayarlar.account_deletion_enabled:
        raise HTTPException(503, 'Hesap silme şu anda kullanıma açık değil.')
    if not ayarlar.supabase_admin_key or not ayarlar.account_deletion_allowed_user_id:
        raise HTTPException(503, 'Hesap silme şu anda kullanılamıyor.')
    if kullanici.user_id != ayarlar.account_deletion_allowed_user_id:
        raise HTTPException(403, 'Bu hesap manuel silme testi için yetkilendirilmedi.')
    async with asynccontextmanager(get_user_db_session)(request, kullanici) as session:
        yield session


Db = Annotated[AsyncSession, Depends(_silme_oturumu, scope='function')]

# The Auth hard delete owns the database transaction. Verify the live FK graph
# before deleting any files. Optional tables may be absent on older schemas.
_SILME_ZINCIRI = (
    ('profiles', 'id', 'auth.users', True),
    ('sphere_sets', 'user_id', 'auth.users', True),
    ('spheres', 'sphere_set_id', 'public.sphere_sets', True),
    ('memories', 'user_id', 'auth.users', True),
    ('memory_images', 'memory_id', 'public.memories', True),
    ('memory_feedback', 'memory_id', 'public.memories', False),
    ('analysis_jobs', 'memory_id', 'public.memories', False),
    ('memory_creation_requests', 'memory_id', 'public.memories', False),
    ('image_predictions', 'image_id', 'public.memory_images', False),
    ('image_prediction_feedback', 'image_id', 'public.image_predictions', False),
)


async def _silme_zincirini_dogrula(db: AsyncSession) -> None:
    for tablo, kolon, ebeveyn, zorunlu in _SILME_ZINCIRI:
        sonuc = await db.scalar(text("""
            SELECT CASE WHEN to_regclass(:tablo) IS NULL THEN NOT :zorunlu
            ELSE EXISTS (
                SELECT 1 FROM pg_constraint c
                JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attname = :kolon
                JOIN pg_attribute p ON p.attrelid = c.confrelid AND p.attname = :ebeveyn_kolon
                WHERE c.conrelid = to_regclass(:tablo) AND c.confrelid = to_regclass(:ebeveyn)
                  AND c.contype = 'f' AND c.confdeltype = 'c' AND c.convalidated
                  AND c.conkey = ARRAY[a.attnum] AND c.confkey = ARRAY[p.attnum]
            ) END
        """), {'tablo': f'public.{tablo}', 'kolon': kolon, 'ebeveyn': ebeveyn, 'zorunlu': zorunlu,
               'ebeveyn_kolon': 'image_id' if ebeveyn == 'public.image_predictions' else 'id'})
        if not sonuc:
            raise HTTPException(503, 'Hesap verilerinin güvenli silme koşulları doğrulanamadı.')


async def _storage_sil(ayarlar, uid, yollar: list[str]) -> None:
    if any(not yol.startswith(f'{uid}/') or any(
        parca in ('', '.', '..') for parca in yol.split('/')
    ) for yol in yollar):
        raise HTTPException(503, 'Hesaba ait dosyalar doğrulanamadı.')
    if not yollar:
        return
    headers = ayarlar.supabase_admin_headers()
    async with httpx.AsyncClient(timeout=15, follow_redirects=False) as istemci:
        for yol in yollar:
            adres = f"{ayarlar.supabase_url}/storage/v1/object/ani-fotograflari/{quote(yol, safe='/')}"
            for deneme in range(2):
                try:
                    yanit = await istemci.delete(adres, headers=headers)
                except httpx.HTTPError:
                    if deneme == 1:
                        raise HTTPException(503, 'Hesaba ait dosyalar güvenli şekilde silinemedi.') from None
                    await asyncio.sleep(0.15)
                    continue
                if yanit.status_code in (200, 204, 404):
                    break  # DELETE idempotent: yoksa da hedef temizdir.
                if yanit.status_code >= 500 and deneme == 0:
                    await asyncio.sleep(0.15)
                    continue
                raise HTTPException(503, 'Hesaba ait dosyalar güvenli şekilde silinemedi.')


async def _kullanici_dosyalari(db: AsyncSession, uid) -> list[str]:
    # Storage SELECT runs under authenticated RLS and includes photo uploads
    # that never acquired a memory row, including avatars.
    return list((await db.scalars(text("""
        SELECT name FROM storage.objects
        WHERE bucket_id = 'ani-fotograflari' AND split_part(name, '/', 1) = :uid
          AND (owner_id IS NULL OR owner_id = :uid)
        ORDER BY name
    """), {'uid': str(uid)})).all())


@router.delete('/v1/me', response_model=AccountDeleteResult)
async def delete_me(veri: AccountDeleteRequest, request: Request, db: Db, kullanici: User):
    ayarlar = request.app.state.ayarlar
    uid = kullanici.user_id
    if not await db.scalar(text('SELECT pg_try_advisory_xact_lock(hashtextextended(:anahtar, 0))'),
                           {'anahtar': f'account-deletion:{uid}'}):
        raise HTTPException(409, 'Bu hesap için silme işlemi zaten devam ediyor.')
    await _silme_zincirini_dogrula(db)
    yollar = await _kullanici_dosyalari(db, uid)
    await _storage_sil(ayarlar, uid, yollar)
    headers = ayarlar.supabase_admin_headers()
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False) as istemci:
            yanit = await istemci.delete(f'{ayarlar.supabase_url}/auth/v1/admin/users/{uid}', headers=headers)
    except httpx.HTTPError:
        raise HTTPException(503, 'Hesap silme sonucu doğrulanamadı. Bazı fotoğraflar silinmiş olabilir.') from None
    if yanit.status_code not in (200, 204):
        raise HTTPException(503, 'Hesap silme tamamlanamadı. Bazı fotoğraflar silinmiş olabilir.')
    return AccountDeleteResult()
