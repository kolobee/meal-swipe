import asyncio
import hashlib
import hmac
import json
import secrets
from collections import OrderedDict
from time import monotonic
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import text

from app.api.recipes import PantryItem, RecipeId, SourceId, StoreId
from app.recipe_sources.base import RecommendationCursor

COOKIE = "meal_session"
LIFETIME = 30 * 86400


def protect(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if request.method != "GET":
        origin = request.headers.get("origin")
        if origin and (origin == "null" or urlsplit(origin).netloc.lower() != request.headers.get("host", "").lower()):
            raise HTTPException(403, "Запрос с другого сайта")
        if (request.url.hostname not in ("localhost", "127.0.0.1", "::1")
                and request.url.scheme != "https" and request.headers.get("x-forwarded-proto") != "https"):
            raise HTTPException(403, "Откройте приложение по HTTPS для входа")


router = APIRouter(prefix="/api/v1/account", tags=["Личный кабинет"], dependencies=[Depends(protect)])


class Credentials(BaseModel):
    login: str = Field(pattern=r"^[A-Za-zА-Яа-яЁё0-9._-]{3,40}$")
    password: SecretStr = Field(min_length=8, max_length=128)


class Selection(BaseModel):
    accepted: list[RecipeId] = Field(default_factory=list, max_length=20)
    skipped: list[RecipeId] = Field(default_factory=list, max_length=100)


class Branch(BaseModel):
    id: StoreId
    address: str = Field(max_length=500)


class PersonalPlan(BaseModel):
    budget: float = Field(default=1000, gt=0, le=1000000)
    period: Literal["day", "week"] = "day"
    mode: Literal["catalog", "demo"] = "catalog"
    pantry: list[PantryItem] = Field(default_factory=list, max_length=120)
    storeIds: dict[SourceId, StoreId] | None = Field(default=None, max_length=12)
    storeLabels: dict[SourceId, Branch] = Field(default_factory=dict, max_length=12)
    recipeSource: SourceId = "themealdb"
    recipeId: RecipeId | None = None
    cursor: RecommendationCursor | None = None
    seen: list[RecipeId] = Field(default_factory=list, max_length=100)
    selections: dict[str, Selection] = Field(default_factory=dict, max_length=32)


class SavePlan(BaseModel):
    revision: int = Field(ge=0)
    plan: PersonalPlan


def derive(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000).hex()


def session_digest(request):
    return hashlib.sha256(request.cookies.get(COOKIE, "").encode()).hexdigest()


async def authenticate(db, request):
    return (await db.execute(text("""SELECT a.id, a.login, a.plan, a.revision FROM accounts a
        JOIN account_sessions s ON s.account_id=a.id WHERE s.digest=:digest AND s.expires_at>now()"""),
        {"digest": session_digest(request)})).mappings().first()


def public(row):
    return {"user": row["login"], "plan": row["plan"], "revision": row["revision"]}


@router.get("")
async def whoami(request: Request):
    async with request.app.state.catalog.sessions() as db:
        row = await authenticate(db, request)
        return public(row) if row else {"user": None}


# Bound expensive password hashing per peer over a rolling 5-minute window.
attempts = OrderedDict()


def limit_attempts(request):
    peer = request.client.host if request.client else ""
    now = monotonic()
    recent = [t for t in attempts.pop(peer, []) if t > now - 300]
    attempts[peer] = recent
    if len(recent) >= 30:
        raise HTTPException(429, "Слишком много попыток. Попробуйте позже.")
    recent.append(now)
    if len(attempts) > 4096:
        attempts.popitem(last=False)


@router.post("/register", status_code=201)
@router.post("/login")
async def enter(body: Credentials, request: Request, response: Response):
    limit_attempts(request)
    login = body.login.casefold()
    password = body.password.get_secret_value()
    async with request.app.state.catalog.sessions.begin() as db:
        if request.url.path.endswith("/register"):
            salt = secrets.token_hex(16)
            digest = await asyncio.to_thread(derive, password, salt)
            row = (await db.execute(text("""INSERT INTO accounts(login,password_hash) VALUES (:login,:hash)
                ON CONFLICT(login) DO NOTHING RETURNING id,login,plan,revision"""),
                {"login": login, "hash": salt + "." + digest})).mappings().first()
            if not row:
                raise HTTPException(409, "Этот логин уже занят")
        else:
            row = (await db.execute(text("SELECT * FROM accounts WHERE login=:login"), {"login": login})).mappings().first()
            salt, expected = row["password_hash"].split(".") if row else ("00"*16, "00"*32)
            actual = await asyncio.to_thread(derive, password, salt)
            if not hmac.compare_digest(actual, expected) or not row:
                raise HTTPException(401, "Проверьте логин и пароль")
        token = secrets.token_urlsafe(32)
        await db.execute(text("DELETE FROM account_sessions WHERE expires_at<=now() OR digest=:old"),
                         {"old": session_digest(request)})
        await db.execute(text("""INSERT INTO account_sessions VALUES (:digest,:id,now()+interval '30 days')"""),
                         {"digest": hashlib.sha256(token.encode()).hexdigest(), "id": row["id"]})
        response.set_cookie(COOKIE, token, max_age=LIFETIME, httponly=True, secure=True, samesite="lax", path="/api/v1/account")
        return public(row)


@router.post("/logout")
async def logout(request: Request, response: Response):
    async with request.app.state.catalog.sessions.begin() as db:
        await db.execute(text("DELETE FROM account_sessions WHERE digest=:digest"), {"digest": session_digest(request)})
    response.delete_cookie(COOKIE, path="/api/v1/account", secure=True, httponly=True, samesite="lax")
    return {"user": None}


@router.put("/plan")
async def save_plan(body: SavePlan, request: Request):
    async with request.app.state.catalog.sessions.begin() as db:
        actor = await authenticate(db, request)
        if not actor:
            raise HTTPException(401, "Войдите в аккаунт")
        revision = await db.scalar(text("""UPDATE accounts SET plan=CAST(:plan AS jsonb), revision=revision+1
            WHERE id=:id AND login=:login AND revision=:revision RETURNING revision"""), {
            "id": actor["id"], "login": request.headers.get("x-plan-owner", ""),
            "plan": json.dumps(body.plan.model_dump(mode="json")), "revision": body.revision})
        if revision is None:
            raise HTTPException(409, "План изменился. Обновите страницу.")
        return {"revision": revision}
