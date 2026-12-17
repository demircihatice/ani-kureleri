"""Authenticated support feedback; credentials never leave the backend."""
import asyncio
import httpx
import smtplib
import ssl
import time
from collections import deque
from email.message import EmailMessage
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from app.core.auth import get_current_user
from app.schemas.auth import DogrulanmisKullanici
from app.schemas.support import SupportFeedbackCreate, SupportFeedbackResult

router = APIRouter(prefix='/v1/support')
User = Annotated[DogrulanmisKullanici, Depends(get_current_user)]
# Single Render process. Keep at most 80 attempts, never store message text.
_gonderimler: deque[tuple[float, str]] = deque()
_kilit = asyncio.Lock()


async def _izin_var_mi(user_id: str) -> bool:
    async with _kilit:
        now = time.monotonic()
        while _gonderimler and now - _gonderimler[0][0] >= 86400:
            _gonderimler.popleft()
        if len(_gonderimler) >= 80:
            return False
        recent = [uid for ts, uid in _gonderimler if now - ts < 600]
        if len(recent) >= 12 or recent.count(user_id) >= 3:
            return False
        _gonderimler.append((now, user_id))
        return True


async def _resend(settings, subject: str, body: str) -> None:
    async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
        response = await client.post(
            'https://api.resend.com/emails',
            headers={'Authorization': 'Bearer ' + settings.resend_api_key.get_secret_value().strip()},
            json={'from': settings.support_from_email, 'to': [settings.support_to_email],
                  'subject': subject, 'text': body},
        )
    if response.status_code == 429:
        raise HTTPException(429, 'E-posta gönderim sınırına ulaşıldı. Lütfen daha sonra deneyin.')
    if not response.is_success:
        raise HTTPException(503, 'Destek e-postası gönderilemedi. Lütfen daha sonra deneyin.')
    result = response.json()
    if not isinstance(result, dict) or not isinstance(result.get('id'), str) or not result['id'].strip():
        raise HTTPException(503, 'E-posta gönderimi doğrulanamadı.')


def _gonder(smtp_host: str, smtp_port: int, smtp_user: str, smtp_password: str,
            sender: str, recipient: str, subject: str, body: str) -> None:
    ileti = EmailMessage()
    ileti['From'] = sender
    ileti['To'] = recipient
    ileti['Subject'] = subject
    ileti.set_content(body)
    with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as istemci:
        istemci.starttls(context=ssl.create_default_context())
        istemci.login(smtp_user, smtp_password)
        if istemci.send_message(ileti):
            raise smtplib.SMTPException('Recipient refused')


@router.post('/feedback', response_model=SupportFeedbackResult)
async def feedback(veri: SupportFeedbackCreate, request: Request, user: User):
    ayarlar = request.app.state.ayarlar
    resend = ayarlar.support_provider == 'resend'
    configured = ayarlar.resend_api_key if resend else (
        ayarlar.smtp_host and ayarlar.smtp_user and ayarlar.smtp_password)
    if not configured or not ayarlar.support_from_email or not ayarlar.support_to_email:
        raise HTTPException(503, 'Destek e-posta hizmeti henüz yapılandırılmadı.')
    if not await _izin_var_mi(str(user.user_id)):
        raise HTTPException(429, 'Kısa sürede çok fazla mesaj gönderildi. Lütfen daha sonra tekrar deneyin.')
    tarih = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())
    ad = user.full_name or 'Belirtilmedi'
    eposta = user.email or 'Belirtilmedi'
    govde = (f'Kategori: {veri.category}\nKullanıcı adı: {ad}\nKullanıcı e-postası: {eposta}\n'
             f'Kullanıcı kimliği: {user.user_id}\nGönderim tarihi: {tarih}\n\nMesaj:\n{veri.message.strip()}')
    subject = f'Anı Küreleri | {veri.category}'
    try:
        if resend:
            await _resend(ayarlar, subject, govde)
        else:
            await asyncio.to_thread(_gonder, ayarlar.smtp_host, ayarlar.smtp_port,
                                    ayarlar.smtp_user, ayarlar.smtp_password.get_secret_value(),
                                    ayarlar.support_from_email, ayarlar.support_to_email, subject, govde)
    except (OSError, smtplib.SMTPException, httpx.HTTPError, ValueError):
        raise HTTPException(503, 'Gönderim doğrulanamadı. Lütfen daha sonra tekrar deneyin.') from None
    return SupportFeedbackResult()
