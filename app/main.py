import asyncio
import logging
import httpx
from app.core.place import PlaceNames
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from pathlib import Path
from hashlib import sha256

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.catalog import router as catalog_router
from app.api.accounts import router as account_router
from app.api.recipes import router as recipe_router
from app.core.settings import Settings
from app.db.catalog import seed_retailers
from app.providers.registry import make_registry
from app.providers.base import ProviderError
from app.recipe_sources.stored import StoredRecipes
from app.recipe_sources.registry import make_recipe_registry
from app.services.catalog import Catalog
from app.services.ingredient_ai import IngredientAnalyzer
from app.services.translation import Translator
from app.workers.sync import periodic_sync

web_dir = Path(__file__).parent / "web"


def create_app(settings: Settings | None = None):
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with AsyncExitStack() as stack:
            engine = create_async_engine(settings.database_url, pool_pre_ping=True, pool_recycle=900)
            stack.push_async_callback(engine.dispose)
            sessions = async_sessionmaker(engine, expire_on_commit=False)
            providers = await make_registry(stack, settings)
            async with sessions.begin() as db:
                await seed_retailers(db, providers.values())
            app.state.catalog = Catalog(providers, sessions, settings)
            place_client = await stack.enter_async_context(httpx.AsyncClient(base_url="https://nominatim.openstreetmap.org",
                headers={"User-Agent": "MealSwipe/0.1 local meal planner"}, timeout=6))
            app.state.places = PlaceNames(place_client)
            upstream = await make_recipe_registry(stack, settings)
            app.state.recipe_sources = {key: StoredRecipes(source, sessions) for key, source in upstream.items()}
            for source in app.state.recipe_sources.values():
                if await source.progress() == "":
                    try:
                        await source.import_page("")
                    except ProviderError as exc:
                        logging.getLogger(__name__).warning("Initial recipe import failed: %s", exc)
            app.state.translator = Translator(settings.translation_model_dir)
            analysis_task = None
            if settings.ingredient_ai_url:
                client = await stack.enter_async_context(httpx.AsyncClient(base_url=settings.ingredient_ai_url, timeout=180, trust_env=False))
                analyzer = IngredientAnalyzer(sessions, client, settings.ingredient_ai_model,
                                              manage_lifecycle=settings.ingredient_ai_manage_lifecycle)
                app.state.catalog.analyzer = analyzer
                analysis_task = asyncio.create_task(analyzer.run())
            sync_task = asyncio.create_task(periodic_sync(app.state.catalog)) if settings.sync_targets else None
            try:
                yield
            finally:
                if analysis_task:
                    analysis_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await analysis_task
                if sync_task:
                    sync_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await sync_task

    api = FastAPI(title="Meal Swipe", version="0.1.0", description="Каталог, предложения, КБЖУ, рецепты и бюджет питания.", lifespan=lifespan)
    api.include_router(catalog_router)
    api.include_router(account_router)
    api.include_router(recipe_router)
    api.mount("/assets", StaticFiles(directory=web_dir), name="assets")

    @api.get("/android/meal-swipe.apk", include_in_schema=False)
    async def android_download():
        apk = Path("/srv/downloads/meal-swipe.apk")
        if not apk.is_file():
            raise HTTPException(404, "Соберите Android-клиент командой gradlew :app:packageForPhone")
        return FileResponse(apk, media_type="application/vnd.android.package-archive", filename=apk.name)

    @api.get("/health", tags=["Источники"])
    async def health():
        async with api.state.catalog.sessions() as db:
            try:
                await db.execute(text("SELECT 1"))
            except (SQLAlchemyError, OSError) as exc:
                raise HTTPException(503, "PostgreSQL недоступен") from exc
        return {"status": "ok", "database": "available"}

    page = (web_dir / "index.html").read_text("utf-8")
    for asset in ("styles.css", "account.js", "app.js", "location.js", "library.js"):
        version = sha256((web_dir / asset).read_bytes()).hexdigest()[:12]
        page = page.replace(f"/assets/{asset}", f"/assets/{asset}?v={version}")

    @api.get("/", include_in_schema=False)
    async def web():
        return HTMLResponse(page, headers={"Cache-Control": "no-cache"})

    return api


app = create_app()
