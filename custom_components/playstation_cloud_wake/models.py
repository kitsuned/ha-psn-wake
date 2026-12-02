"""Small value objects shared by the independent client and Home Assistant."""

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, repr=False)
class Tokens:
    access_token: str
    refresh_token: str
    expires_at: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at,
        }


@dataclass(frozen=True)
class Console:
    duid: str = field(repr=False)
    name: str

    def as_dict(self) -> dict[str, str]:
        return {"duid": self.duid, "name": self.name}
