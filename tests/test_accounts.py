import os
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.accounts import COOKIE, router


@pytest.mark.postgres
@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="Requires an isolated migrated PostgreSQL database")
async def test_carts_are_private_persistent_and_versioned():
    engine = create_async_engine(os.environ["TEST_DATABASE_URL"])
    app = FastAPI()
    app.include_router(router)
    app.state.catalog = SimpleNamespace(sessions=async_sessionmaker(engine))
    options = dict(base_url="https://meal.test", transport=httpx.ASGITransport(app))
    path = "/api/v1/account"
    prefix = uuid4().hex[:12]
    a = {"login": prefix + "a", "password": "test-only-password"}
    b = {**a, "login": prefix + "b"}
    cart = {"revision": 0, "plan": {"budget": 1750, "selections": {"day:catalog": {"accepted": ["53100"]}}}}
    try:
        async with httpx.AsyncClient(**options) as tablet, httpx.AsyncClient(**options) as phone:
            assert (await tablet.get(path)).json() == {"user": None}
            assert (await tablet.put(path + "/plan", json=cart)).status_code == 401
            assert (await tablet.post(path + "/register", json=a)).status_code == 201
            assert (await phone.post(path + "/register", json=b)).status_code == 201
            assert (await phone.post(path + "/register", json=a)).status_code == 409
            owner = {"X-Plan-Owner": a["login"]}
            assert (await tablet.put(path + "/plan", json=cart, headers=owner)).json() == {"revision": 1}
            assert (await phone.get(path)).json()["plan"] == {}
            assert (await phone.put(path + "/plan", json=cart, headers=owner)).status_code == 409
            assert (await phone.post(path + "/login", json={**a, "password":"incorrect"})).status_code == 401
            assert (await phone.post(path + "/login", json=a)).status_code == 200
            remote = (await phone.get(path)).json()
            assert remote["plan"]["budget"] == 1750
            assert remote["plan"]["selections"]["day:catalog"]["accepted"] == ["53100"]
            assert (await phone.put(path + "/plan", json=cart, headers=owner)).status_code == 409
            assert (await phone.post(path + "/logout", headers={"Origin":"https://other.test"})).status_code == 403
            token = phone.cookies[COOKIE]
            assert (await phone.post(path + "/logout")).status_code == 200
            assert (await phone.get(path, headers={"Cookie": f"{COOKIE}={token}"})).json() == {"user": None}
            assert (await tablet.get(path)).json()["user"] == a["login"]
    finally:
        await engine.dispose()
