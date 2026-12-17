from typing import Literal

from pydantic import BaseModel


class AccountDeleteRequest(BaseModel):
    confirmation: Literal['HESABIMI SİL']


class AccountDeleteResult(BaseModel):
    deleted: Literal[True] = True
