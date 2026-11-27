from typing import Literal

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class SyncTarget(BaseModel):
    provider: str = Field(min_length=1, max_length=40)
    kind: Literal["catalog", "price", "stock", "nutrition"]
    query: str = Field(min_length=1, max_length=120)
    store_id: str | None = Field(default=None, max_length=80)
    channel: Literal["pickup", "delivery"] = "pickup"
    limit: int = Field(default=5, ge=1, le=10)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://meals:meals-local@localhost:5432/meals"
    admin_token: SecretStr = SecretStr("")
    disabled_providers: str = ""
    off_contact: str = ""
    mealdb_api_key: SecretStr = SecretStr("1")
    ingredient_ai_url: str = ""
    ingredient_ai_model: str = "qwen3-14b-q4km"
    ingredient_ai_manage_lifecycle: bool = False
    translation_model_dir: str = "models"
    sync_targets: list[SyncTarget] = []
    price_refresh_minutes: int = Field(default=45, gt=0)
    stock_refresh_minutes: int = Field(default=60, gt=0)
    catalog_refresh_minutes: int = Field(default=1440, gt=0)
    nutrition_refresh_minutes: int = Field(default=14400, gt=0)
