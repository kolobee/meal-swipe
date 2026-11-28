"""Read recipes locally. Only import_page contacts the upstream provider."""
import asyncio
import json
from urllib.parse import urlsplit

from sqlalchemy import text

from app.recipe_sources.base import RecipeBatch


class StoredRecipes:
    def __init__(self, upstream, sessions):
        self.upstream = upstream
        self.sessions = sessions
        self.id, self.name, self.language = upstream.id, upstream.name, upstream.language

    async def rows(self, sql, **params):
        async with self.sessions() as db:
            result = await db.execute(text(sql), {"source": self.id, **params})
            return result.scalars().all()

    async def progress(self):
        values = await self.rows("SELECT cursor FROM recipe_imports WHERE source=:source")
        return values[0] if values else ""

    async def import_page(self, expected):
        async with self.sessions.begin() as db:
            params = {"source": self.id}
            await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:source))"), params)
            cursor = (await db.execute(text("SELECT cursor FROM recipe_imports WHERE source=:source"), params)).first()
            token = cursor[0] if cursor else ""
            if token is None or token != expected:
                return {"added": 0, "cursor": token}
            batch = await self.upstream.discover(token or None)
            known = set((await db.execute(text("SELECT external_id FROM recipes WHERE source=:source"), params)).scalars())
            fresh = [r for r in batch.items if r["id"] not in known]

            async def prepare(record):
                path = urlsplit(record.get("image_url") or "").path
                filename = path.rsplit("/", 1)[-1]
                image = await self.upstream.photo(filename) if filename else None
                local = dict(record, original_image_url=None, image_url=record["image_url"] if image else None)
                return dict(source=self.id, external_id=record["id"], data=json.dumps(local),
                            filename=filename or None, photo=image[0] if image else None,
                            media_type=image[1] if image else None)

            records = await asyncio.gather(*(prepare(r) for r in fresh))
            if records:
                await db.execute(text("""INSERT INTO recipes(source,external_id,data,filename,photo,media_type)
                    VALUES (:source,:external_id,CAST(:data AS jsonb),:filename,:photo,:media_type)"""), records)
            await db.execute(text("""INSERT INTO recipe_imports VALUES (:source,:cursor)
                ON CONFLICT (source) DO UPDATE SET cursor=EXCLUDED.cursor"""), {**params, "cursor": batch.next_cursor})
            return {"added": len(records), "cursor": batch.next_cursor}

    async def discover(self, cursor):
        offset = int(cursor) if cursor and cursor.isdecimal() and len(cursor) < 10 else 0
        items = await self.rows("SELECT data FROM recipes WHERE source=:source ORDER BY seq LIMIT 41 OFFSET :offset", offset=offset)
        return RecipeBatch(items[:40], str(offset + 40) if len(items) > 40 else None)

    async def search(self, query, limit):
        return await self.rows("""SELECT data FROM recipes WHERE source=:source
            AND strpos(lower(data->>'name'),lower(:q))>0 ORDER BY seq LIMIT :limit""", q=query, limit=limit)

    async def categories(self):
        values = await self.rows("SELECT DISTINCT data->>'category' AS c FROM recipes WHERE source=:source ORDER BY c")
        return [{"id": c, "name": c} for c in values if c]

    async def category(self, category):
        if not category:
            return await self.rows("SELECT data FROM recipes WHERE source=:source ORDER BY seq DESC")
        return await self.rows("SELECT data FROM recipes WHERE source=:source AND data->>'category'=:category ORDER BY seq DESC", category=category)

    async def lookup(self, recipe_id):
        items = await self.rows("SELECT data FROM recipes WHERE source=:source AND external_id=:id", id=recipe_id)
        return items[0] if items else None

    async def translated_steps(self, revisions):
        async with self.sessions() as db:
            rows = await db.execute(text("""SELECT t.external_id, t.steps
                FROM jsonb_each_text(CAST(:revisions AS jsonb)) AS wanted(id, revision)
                JOIN recipe_step_translations t ON t.external_id=wanted.id AND t.revision=wanted.revision
                WHERE t.source=:source"""), {"source": self.id, "revisions": json.dumps(revisions)})
            return dict(rows.all())

    async def save_translated_steps(self, updates):
        async with self.sessions.begin() as db:
            # Concurrent requests can translate different steps of a partially translated recipe.
            await db.execute(text("""INSERT INTO recipe_step_translations AS saved(source, external_id, revision, steps)
                SELECT r.source, r.external_id, u.revision, u.steps
                FROM jsonb_to_recordset(CAST(:updates AS jsonb)) AS u(id text, revision text, steps jsonb)
                JOIN recipes r ON r.source=:source AND r.external_id=u.id
                ORDER BY r.external_id, u.revision
                ON CONFLICT (source, external_id, revision) DO UPDATE SET steps=EXCLUDED.steps || saved.steps"""),
                {"source": self.id, "updates": json.dumps(updates, ensure_ascii=False)})

    async def photo(self, filename):
        async with self.sessions() as db:
            row = (await db.execute(text("SELECT photo,media_type FROM recipes WHERE source=:source AND filename=:f AND photo IS NOT NULL LIMIT 1"),
                                    {"source": self.id, "f": filename})).first()
            return tuple(row) if row else None
