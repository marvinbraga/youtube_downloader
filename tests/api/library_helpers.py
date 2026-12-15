"""Shared helpers for the categories/trails API tests (temp SQLite DB)."""

import asyncio

from sqlalchemy import func, select, update

import app.db.database as database
from app.db.models import MediaCategory, StudyTrailItem


def seed(*objs) -> None:
    async def _go():
        async with database.get_db_context() as session:
            session.add_all(list(objs))

    asyncio.run(_go())


def set_columns(model, item_id: str, **values) -> None:
    async def _go():
        async with database.get_db_context() as session:
            await session.execute(
                update(model).where(model.id == item_id).values(**values)
            )

    asyncio.run(_go())


def count_links(media_type: str, media_id: str) -> tuple[int, int]:
    """Raw row counts in (media_categories, study_trail_items) for one media."""

    async def _go():
        async with database.get_db_context() as session:
            categories = await session.scalar(
                select(func.count()).where(
                    MediaCategory.media_type == media_type,
                    MediaCategory.media_id == media_id,
                )
            )
            items = await session.scalar(
                select(func.count()).where(
                    StudyTrailItem.media_type == media_type,
                    StudyTrailItem.media_id == media_id,
                )
            )
            return categories, items

    return asyncio.run(_go())


def create_category(client, name: str, color: str | None = None) -> dict:
    body = {"name": name}
    if color is not None:
        body["color"] = color
    resp = client.post("/categories", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


def assign(client, media_type: str, media_id: str, category_ids: list[str]):
    return client.put(
        f"/categories/assign/{media_type}/{media_id}",
        json={"category_ids": category_ids},
    )


def create_trail(client, name: str = "Trilha", **extra) -> dict:
    resp = client.post("/trails", json={"name": name, **extra})
    assert resp.status_code == 201, resp.text
    return resp.json()


def add_item(client, trail_id: str, media_type: str, media_id: str, **extra):
    return client.post(
        f"/trails/{trail_id}/items",
        json={"media_type": media_type, "media_id": media_id, **extra},
    )
