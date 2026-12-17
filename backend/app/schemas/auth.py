from uuid import UUID

from pydantic import BaseModel, ConfigDict


class DogrulanmisKullanici(BaseModel):
    model_config = ConfigDict(frozen=True)
    user_id: UUID
    email: str | None = None
    full_name: str | None = None
