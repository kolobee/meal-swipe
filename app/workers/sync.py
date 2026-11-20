import asyncio
import logging
from time import monotonic

from app.core.normalize import gtin
from app.db.models import SyncJob
from app.schemas.catalog import Context, utcnow

logger = logging.getLogger(__name__)


async def run_target(catalog, target):
    provider = catalog.providers[target.provider]
    started, start = utcnow(), monotonic()
    context = Context(store_id=target.store_id, channel=target.channel)
    detail = None
    processed = 0
    if target.kind == "nutrition":
        if not gtin(target.query) or "barcode" not in provider.capabilities or provider.blocked:
            outcome = {"status": "unavailable", "detail": "Нужен GTIN и провайдер с поиском по штрихкоду"}
            rows = []
        else:
            item, outcome = await catalog.request(provider, "barcode", provider.get_barcode(target.query, context))
            rows = [item] if item else []
    elif "search" in provider.capabilities and not provider.blocked:
        rows, outcome = await catalog.request(provider, target.kind, provider.search_products(target.query, context, target.limit))
    else:
        rows = []
        outcome = {"status": "unavailable", "detail": provider.detail}
    try:
        imported = await catalog.import_batches([(provider.id, rows or [])])
        processed = len(imported)
        if rows and not imported:
            detail = "Импорт пропущен из-за конфликта фасовки"
    except Exception:
        logger.exception("Sync import failed for %s", provider.id)
        detail = "Ошибка записи в PostgreSQL"
    detail = detail or outcome.get("detail")
    async with catalog.sessions.begin() as db:
        job = SyncJob(
            provider=provider.id, kind=target.kind,
            state="succeeded" if not detail and outcome["status"] == "available" else "failed",
            target=target.model_dump(mode="json"), processed=processed, error=detail,
            started_at=started, finished_at=utcnow(), duration_ms=int((monotonic() - start) * 1000),
        )
        db.add(job)
        await db.flush()
        return {"id": job.id, "state": job.state, "processed": processed, "error": detail}


async def periodic_sync(catalog):
    targets = catalog.settings.sync_targets
    pending = [monotonic()] * len(targets)
    while targets:
        for index, target in enumerate(targets):
            if pending[index] > monotonic():
                continue
            interval = getattr(catalog.settings, f"{target.kind}_refresh_minutes")
            pending[index] = monotonic() + interval * 60
            if target.provider not in catalog.providers:
                logger.error("Unknown sync provider: %s", target.provider)
                continue
            try:
                await run_target(catalog, target)
            except Exception:
                logger.exception("Sync job failed for %s", target.provider)
        await asyncio.sleep(max(1, min(pending) - monotonic()))
