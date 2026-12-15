"""Response of /v1/skin (contract/openapi.yaml)."""

from datetime import date

from pydantic import BaseModel, Field


class SkinTextOut(BaseModel):
    fa: str
    en: str


class SkinBannerOut(BaseModel):
    background: str
    text: str
    title: SkinTextOut
    subtitle: SkinTextOut
    image: str | None


class SkinBodyOut(BaseModel):
    id: str
    start: date = Field(alias="from")
    end: date = Field(alias="to")
    light: dict[str, str]
    dark: dict[str, str]
    banner: SkinBannerOut
    cover: str | None


class SkinOut(BaseModel):
    skin: SkinBodyOut | None
