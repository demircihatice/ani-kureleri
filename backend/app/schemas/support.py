from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


DestekKategorisi = Literal['Öneri', 'Şikâyet', 'Tavsiye', 'Teknik sorun', 'Soru', 'Diğer']


class SupportFeedbackCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    category: DestekKategorisi
    message: str = Field(min_length=3, max_length=4000)


class SupportFeedbackResult(BaseModel):
    sent: Literal[True] = True
