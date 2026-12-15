# app/models/library.py
"""Request models for categories and study trails ("trilhas")."""

from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, StringConstraints

HEX_COLOR_PATTERN = r"^#[0-9A-Fa-f]{6}$"

CategoryName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)
]
TrailName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
HexColor = Annotated[str, StringConstraints(pattern=HEX_COLOR_PATTERN)]
LongText = Annotated[str, StringConstraints(max_length=2000)]
MediaType = Literal["audio", "video"]
TrailItemMode = Literal["media", "transcription"]


class _LibraryRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")


class CategoryCreate(_LibraryRequest):
    name: CategoryName
    color: Optional[HexColor] = None


class CategoryUpdate(_LibraryRequest):
    """Partial update: omitted fields are kept, ``color: null`` clears it."""

    name: Optional[CategoryName] = None
    color: Optional[HexColor] = None


class CategoryAssign(_LibraryRequest):
    category_ids: list[str]


class TrailCreate(_LibraryRequest):
    name: TrailName
    description: Optional[LongText] = None
    color: Optional[HexColor] = None


class TrailUpdate(_LibraryRequest):
    """Partial update: omitted fields are kept, explicit ``null`` clears
    ``description``/``color`` (``name`` cannot be cleared)."""

    name: Optional[TrailName] = None
    description: Optional[LongText] = None
    color: Optional[HexColor] = None


class TrailItemCreate(_LibraryRequest):
    media_type: MediaType
    media_id: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    mode: TrailItemMode = "media"
    note: Optional[LongText] = None


class TrailItemUpdate(_LibraryRequest):
    """Partial update: ``note: null`` clears the note."""

    note: Optional[LongText] = None
    completed: Optional[bool] = None


class TrailOrder(_LibraryRequest):
    item_ids: list[str]
