"""Yalnızca backend/.env dosyasından okunan, başlangıçta doğrulanan ayarlar."""

from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Ayarlar(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / '.env',
        env_file_encoding='utf-8', extra='ignore', hide_input_in_errors=True,
    )

    app_env: Literal['development', 'test', 'production'] = 'development'
    app_host: str = '127.0.0.1'
    app_port: int = Field(default=8000, ge=1, le=65535)
    supabase_url: str
    supabase_jwt_issuer: str = ''
    supabase_jwt_audience: str = 'authenticated'
    cors_origins: list[str] = []
    database_runtime_url: SecretStr | None = None
    database_migration_url: SecretStr | None = None
    database_connection_mode: Literal['direct', 'session'] = 'session'
    database_ssl_ca_file: str | None = None
    database_pool_size: int = Field(default=2, ge=1, le=10)
    analysis_simulation_enabled: bool = False
    db_check_enabled: bool = False
    alembic_baseline_confirmed: bool = False
    ml_enabled: bool = False
    ml_photo_detector: str | None = None
    ml_checkpoint: str = str(Path(__file__).resolve().parents[3] / 'ml/artifacts/A22/best_model.pt')
    # Destek ve hesap silme sırları yalnızca backend ortamında tutulur.
    support_provider: Literal['smtp', 'resend'] = 'smtp'
    resend_api_key: SecretStr | None = None
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_user: str | None = None
    smtp_password: SecretStr | None = None
    support_from_email: str | None = None
    support_to_email: str | None = None
    # Supabase'in yeni server-only sb_secret_* anahtarı. Eski servis rolü anahtarı
    # geriye dönük uyumluluk için tutulur; yeni anahtar varsa önceliklidir.
    supabase_secret_key: SecretStr | None = None
    supabase_service_role_key: SecretStr | None = None
    account_deletion_enabled: bool = False
    account_deletion_allowed_user_id: UUID | None = None

    @model_validator(mode='before')
    @classmethod
    def bos_db_alanlari(cls, values):
        if isinstance(values, dict):
            values = dict(values)
            for key in ('database_runtime_url', 'database_migration_url', 'database_ssl_ca_file', 'ml_photo_detector',
                        'resend_api_key', 'smtp_host', 'smtp_user', 'smtp_password', 'support_from_email', 'support_to_email',
                        'supabase_secret_key', 'supabase_service_role_key',
                        'account_deletion_allowed_user_id'):
                if values.get(key) == '':
                    values[key] = None
        return values

    @model_validator(mode='after')
    def ayarlari_dogrula(self):
        self.supabase_url = self.supabase_url.rstrip('/')
        adres = urlsplit(self.supabase_url)
        if (adres.scheme != 'https' or not adres.hostname or adres.username
                or adres.password or adres.query or adres.fragment or adres.path):
            raise ValueError('SUPABASE_URL geçerli bir HTTPS proje adresi olmalıdır.')
        beklenen = self.supabase_url + '/auth/v1'
        if self.supabase_jwt_issuer and self.supabase_jwt_issuer != beklenen:
            raise ValueError('JWT issuer proje adresiyle eşleşmelidir.')
        self.supabase_jwt_issuer = beklenen
        if self.supabase_jwt_audience != 'authenticated':
            raise ValueError('Bu uygulama yalnızca authenticated audience kabul eder.')
        if self.account_deletion_enabled:
            if self.app_env == 'test':
                raise ValueError('Test ortamında hesap silme etkinleştirilemez.')
            if self.account_deletion_allowed_user_id is None:
                raise ValueError('Hesap silme için izinli test kullanıcı UUIDsi gereklidir.')
            if self.app_env == 'production':
                if not self.database_runtime_url:
                    raise ValueError('Hesap silme için runtime DB bağlantısı gereklidir.')
                if not self.supabase_secret_key or not self.supabase_secret_key.get_secret_value().strip().startswith('sb_secret_'):
                    raise ValueError('Hesap silme için sunucuya özel Supabase Secret API Key gereklidir.')
        for origin in self.cors_origins:
            parcalar = urlsplit(origin)
            if (origin == '*' or parcalar.scheme not in ('http', 'https')
                    or not parcalar.netloc or parcalar.path or parcalar.query
                    or parcalar.fragment or parcalar.username or parcalar.password):
                raise ValueError('CORS listesinde yalnızca açık origin adresleri kullanılabilir.')
        # Ayrıntılı URL doğrulaması bağlantı modülünde yapılır; değerler repr'da maskelenir.
        if self.database_runtime_url and self.database_migration_url:
            if self.database_runtime_url.get_secret_value() == self.database_migration_url.get_secret_value():
                raise ValueError('Runtime ve migration bağlantıları ayrı olmalıdır.')
        return self

    @property
    def jwks_url(self) -> str:
        return self.supabase_jwt_issuer + '/.well-known/jwks.json'

    @property
    def supabase_admin_key(self) -> SecretStr | None:
        """Server-only key for Supabase Admin/Storage REST calls.

        SUPABASE_SECRET_KEY is preferred; the legacy service-role setting remains
        available during key rotation. The value is never included in logs.
        """
        return self.supabase_secret_key or self.supabase_service_role_key

    def supabase_admin_headers(self) -> dict[str, str]:
        """Headers accepted by Supabase REST and SDK-compatible admin clients."""
        if self.supabase_secret_key is not None:
            # Opaque sb_secret_* keys must be sent as apikey. Supabase may try
            # to parse a Bearer sb_secret_* value as a JWT and reject it.
            return {'apikey': self.supabase_secret_key.get_secret_value()}
        if self.supabase_service_role_key is None:
            return {}
        value = self.supabase_service_role_key.get_secret_value()
        return {'apikey': value, 'Authorization': f'Bearer {value}'}
