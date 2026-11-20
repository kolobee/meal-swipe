from dataclasses import dataclass
from typing import Literal, NotRequired, Protocol, TypedDict

from pydantic import BaseModel, Field


class RecipeCategory(TypedDict):
    id: str
    name: str


class RecipeIngredient(TypedDict):
    name: str
    quantity: str | None
    usage: NotRequired[Literal["frying_oil"]]


class RecipeRecord(TypedDict):
    id: str
    name: str
    category: str | None
    image_url: str | None
    original_image_url: str | None
    url: str | None
    source: str
    instructions: str | None
    ingredients: list[RecipeIngredient]
    servings: NotRequired[int | None]


@dataclass
class RecipeBatch:
    items: list[RecipeRecord]
    next_cursor: str | None


class RecommendationCursor(BaseModel):
    token: str | None = Field(default=None, min_length=1, max_length=100)
    offset: int = Field(default=0, ge=0, le=10000)


class RecipeSource(Protocol):
    id: str
    name: str
    language: str

    async def search(self, query: str, limit: int) -> list[RecipeRecord]: ...

    async def categories(self) -> list[RecipeCategory]: ...

    async def category(self, category: str) -> list[RecipeRecord]: ...

    async def lookup(self, recipe_id: str) -> RecipeRecord | None: ...

    async def discover(self, cursor: str | None) -> RecipeBatch: ...
