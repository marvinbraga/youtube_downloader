# app/uwtv/library_routes.py
"""Library organisation endpoints: categories and study trails ("trilhas").

Associations are keyed by ``(media_type, media_id)`` — audio and video ids can
collide — where ``media_id`` is the DB primary key. Must not import from
``app.uwtv.main`` (that module includes this router).
"""

from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from loguru import logger
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import get_db_context
from app.db.models import (
    MEDIA_TYPES,
    TRAIL_ITEM_MODES,
    Category,
    StudyTrail,
    StudyTrailItem,
)
from app.db.repositories import (
    CategoryRepository,
    MediaRef,
    MediaRow,
    StudyTrailRepository,
    load_media,
    media_exists,
)
from app.models.library import (
    CategoryAssign,
    CategoryCreate,
    CategoryUpdate,
    TrailCreate,
    TrailItemCreate,
    TrailItemUpdate,
    TrailOrder,
    TrailUpdate,
)
from app.services.securities import verify_token

router = APIRouter(tags=["library"], dependencies=[Depends(verify_token)])

DUPLICATE_CATEGORY_DETAIL = "Já existe uma categoria com este nome"
DUPLICATE_TRAIL_ITEM_DETAIL = "Esta mídia já está na trilha neste modo"


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def _summary(
    counts: dict[str, int], categories: dict[str, Category]
) -> list[dict[str, Any]]:
    """Category summary entries sorted by count desc, then name."""
    entries = [
        {
            "id": category.id,
            "name": category.name,
            "color": category.color,
            "count": count,
        }
        for category_id, count in counts.items()
        if count > 0 and (category := categories.get(category_id)) is not None
    ]
    entries.sort(key=lambda e: (-e["count"], e["name"].casefold(), e["id"]))
    return entries


def _category_dict(
    category: Category, counts: Optional[dict[str, int]]
) -> dict[str, Any]:
    counts = counts or {}
    return {
        "id": category.id,
        "name": category.name,
        "color": category.color,
        "created_date": _iso(category.created_date),
        "audio_count": counts.get("audio", 0),
        "video_count": counts.get("video", 0),
    }


def _item_dict(item: StudyTrailItem, media: Optional[MediaRow]) -> dict[str, Any]:
    available = media is not None and (
        item.mode == "media" or media.transcription_status == "ended"
    )
    return {
        "id": item.id,
        "trail_id": item.trail_id,
        "media_type": item.media_type,
        "media_id": item.media_id,
        "mode": item.mode,
        "position": item.position,
        "note": item.note,
        "completed": item.completed_at is not None,
        "completed_at": _iso(item.completed_at),
        "created_date": _iso(item.created_date),
        "media": media.to_dict() if media is not None else None,
        "available": available,
    }


async def _categories_by_id(session: AsyncSession) -> dict[str, Category]:
    return {c.id: c for c in await CategoryRepository(session).get_all()}


async def _trail_dicts(
    session: AsyncSession,
    trails: list[StudyTrail],
    contains_ref: Optional[MediaRef] = None,
) -> list[dict[str, Any]]:
    """Trail dicts with counts/categories computed by GROUP BY (no N+1)."""
    repo = StudyTrailRepository(session)
    trail_ids = [t.id for t in trails]
    stats = await repo.item_stats(trail_ids)
    category_rows = await repo.category_counts(trail_ids)
    categories = await _categories_by_id(session) if category_rows else {}
    per_trail: dict[str, dict[str, int]] = {}
    for trail_id, category_id, count in category_rows:
        per_trail.setdefault(trail_id, {})[category_id] = count
    modes = await repo.modes_for_media(*contains_ref) if contains_ref else {}

    result = []
    for trail in trails:
        item_count, completed_count = stats.get(trail.id, (0, 0))
        trail_modes = modes.get(trail.id, set())
        result.append(
            {
                "id": trail.id,
                "name": trail.name,
                "description": trail.description,
                "color": trail.color,
                "created_date": _iso(trail.created_date),
                "modified_date": _iso(trail.modified_date),
                "item_count": item_count,
                "completed_count": completed_count,
                "categories": _summary(per_trail.get(trail.id, {}), categories),
                "contains": [m for m in TRAIL_ITEM_MODES if m in trail_modes],
            }
        )
    return result


async def _trail_detail(session: AsyncSession, trail: StudyTrail) -> dict[str, Any]:
    """Trail dict plus its items (ordered by position) with media inlined."""
    await session.flush()
    data = (await _trail_dicts(session, [trail]))[0]
    items = await StudyTrailRepository(session).get_items(trail.id)
    media = await load_media(session, [(i.media_type, i.media_id) for i in items])
    data["items"] = [
        _item_dict(item, media.get((item.media_type, item.media_id))) for item in items
    ]
    return data


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _validate_media_type(media_type: str) -> None:
    if media_type not in MEDIA_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Tipo de mídia inválido: {media_type}. Use 'audio' ou 'video'.",
        )


def _media_not_found(media_type: str, media_id: str) -> HTTPException:
    label = "Áudio" if media_type == "audio" else "Vídeo"
    return HTTPException(status_code=404, detail=f"{label} não encontrado: {media_id}")


def _clean_text(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    return value.strip() or None


async def _get_category_or_404(repo: CategoryRepository, category_id: str) -> Category:
    category = await repo.get_by_id(category_id)
    if category is None:
        raise HTTPException(
            status_code=404, detail=f"Categoria não encontrada: {category_id}"
        )
    return category


async def _get_trail_or_404(repo: StudyTrailRepository, trail_id: str) -> StudyTrail:
    trail = await repo.get_by_id(trail_id)
    if trail is None:
        raise HTTPException(
            status_code=404, detail=f"Trilha não encontrada: {trail_id}"
        )
    return trail


async def _get_item_or_404(
    repo: StudyTrailRepository, trail_id: str, item_id: str
) -> StudyTrailItem:
    item = await repo.get_item(trail_id, item_id)
    if item is None:
        raise HTTPException(
            status_code=404, detail=f"Item não encontrado na trilha: {item_id}"
        )
    return item


# ---------------------------------------------------------------------------
# Categories — static paths first, then parameterized ones
# ---------------------------------------------------------------------------


@router.get("/categories")
async def list_categories() -> list[dict[str, Any]]:
    """Lista categorias (ordem alfabética) com contagem de áudios e vídeos."""
    async with get_db_context() as session:
        repo = CategoryRepository(session)
        counts = await repo.media_counts()
        return [_category_dict(c, counts.get(c.id)) for c in await repo.get_all()]


@router.post("/categories", status_code=201)
async def create_category(payload: CategoryCreate) -> dict[str, Any]:
    """Cria uma categoria (nome único, sem diferenciar maiúsculas)."""
    async with get_db_context() as session:
        repo = CategoryRepository(session)
        if await repo.find_by_name(payload.name) is not None:
            raise HTTPException(status_code=409, detail=DUPLICATE_CATEGORY_DETAIL)
        try:
            category = await repo.create(payload.name, payload.color)
        except IntegrityError as exc:
            raise HTTPException(
                status_code=409, detail=DUPLICATE_CATEGORY_DETAIL
            ) from exc
        logger.info(f"Categoria criada: {category.id}")
        return _category_dict(category, None)


@router.get("/categories/assignments")
async def get_category_assignments() -> dict[str, dict[str, list[str]]]:
    """Mapa ``{audio|video: {media_id: [category_id, ...]}}`` de mídias existentes."""
    async with get_db_context() as session:
        rows = await CategoryRepository(session).assignments()
    result: dict[str, dict[str, list[str]]] = {"audio": {}, "video": {}}
    for media_type, media_id, category_id in rows:
        result[media_type].setdefault(media_id, []).append(category_id)
    return result


@router.get("/categories/by-folder")
async def get_categories_by_folder() -> dict[str, list[dict[str, Any]]]:
    """Resumo de categorias por pasta/playlist/álbum (mídias diretas)."""
    async with get_db_context() as session:
        repo = CategoryRepository(session)
        rows = await repo.folder_counts()
        if not rows:
            return {}
        categories = await _categories_by_id(session)
    per_folder: dict[str, dict[str, int]] = {}
    for folder_id, category_id, count in rows:
        folder_counts = per_folder.setdefault(folder_id, {})
        folder_counts[category_id] = folder_counts.get(category_id, 0) + count
    result = {}
    for folder_id, counts in per_folder.items():
        summary = _summary(counts, categories)
        if summary:
            result[folder_id] = summary
    return result


@router.put("/categories/assign/{media_type}/{media_id}")
async def assign_categories(
    media_type: str, media_id: str, payload: CategoryAssign
) -> dict[str, Any]:
    """Substitui o conjunto completo de categorias de uma mídia."""
    _validate_media_type(media_type)
    category_ids = list(dict.fromkeys(payload.category_ids))
    async with get_db_context() as session:
        if not await media_exists(session, media_type, media_id):
            raise _media_not_found(media_type, media_id)
        repo = CategoryRepository(session)
        known = await repo.existing_ids(category_ids)
        unknown = [cid for cid in category_ids if cid not in known]
        if unknown:
            raise HTTPException(
                status_code=400,
                detail=f"Categorias não encontradas: {', '.join(unknown)}",
            )
        await repo.replace_media_categories(media_type, media_id, category_ids)
    return {
        "media_type": media_type,
        "media_id": media_id,
        "category_ids": category_ids,
    }


@router.put("/categories/{category_id}")
async def update_category(category_id: str, payload: CategoryUpdate) -> dict[str, Any]:
    """Atualiza nome e/ou cor de uma categoria."""
    fields = payload.model_fields_set
    async with get_db_context() as session:
        repo = CategoryRepository(session)
        category = await _get_category_or_404(repo, category_id)
        if "name" in fields:
            if payload.name is None:
                raise HTTPException(
                    status_code=422, detail="O nome da categoria é obrigatório"
                )
            if await repo.find_by_name(payload.name, exclude_id=category_id):
                raise HTTPException(status_code=409, detail=DUPLICATE_CATEGORY_DETAIL)
            category.name = payload.name
        if "color" in fields:
            category.color = payload.color
        try:
            await session.flush()
        except IntegrityError as exc:
            raise HTTPException(
                status_code=409, detail=DUPLICATE_CATEGORY_DETAIL
            ) from exc
        counts = (await repo.media_counts()).get(category_id)
        return _category_dict(category, counts)


@router.delete("/categories/{category_id}")
async def delete_category(category_id: str) -> dict[str, Any]:
    """Exclui uma categoria e remove suas associações com mídias."""
    async with get_db_context() as session:
        repo = CategoryRepository(session)
        await _get_category_or_404(repo, category_id)
        await repo.delete(category_id)
    logger.info(f"Categoria excluída: {category_id}")
    return {"message": "Categoria excluída com sucesso", "id": category_id}


# ---------------------------------------------------------------------------
# Study trails ("trilhas")
# ---------------------------------------------------------------------------


@router.get("/trails")
async def list_trails(
    media_type: Optional[str] = Query(None),
    media_id: Optional[str] = Query(None),
) -> list[dict[str, Any]]:
    """Lista trilhas; com media_type+media_id, informa em ``contains`` os modos
    em que a mídia já está em cada trilha."""
    media_type = media_type or None
    media_id = media_id or None
    if (media_type is None) != (media_id is None):
        raise HTTPException(
            status_code=400,
            detail="Informe media_type e media_id juntos",
        )
    contains_ref: Optional[MediaRef] = None
    if media_type is not None and media_id is not None:
        _validate_media_type(media_type)
        contains_ref = (media_type, media_id)
    async with get_db_context() as session:
        trails = await StudyTrailRepository(session).get_all()
        return await _trail_dicts(session, trails, contains_ref)


@router.post("/trails", status_code=201)
async def create_trail(payload: TrailCreate) -> dict[str, Any]:
    """Cria uma trilha de estudo vazia."""
    async with get_db_context() as session:
        trail = await StudyTrailRepository(session).create(
            payload.name, _clean_text(payload.description), payload.color
        )
        logger.info(f"Trilha criada: {trail.id}")
        return await _trail_detail(session, trail)


@router.get("/trails/{trail_id}")
async def get_trail(trail_id: str) -> dict[str, Any]:
    """Detalhe da trilha com itens ordenados por posição."""
    async with get_db_context() as session:
        trail = await _get_trail_or_404(StudyTrailRepository(session), trail_id)
        return await _trail_detail(session, trail)


@router.put("/trails/{trail_id}")
async def update_trail(trail_id: str, payload: TrailUpdate) -> dict[str, Any]:
    """Atualiza nome, descrição e/ou cor da trilha."""
    fields = payload.model_fields_set
    async with get_db_context() as session:
        trail = await _get_trail_or_404(StudyTrailRepository(session), trail_id)
        if "name" in fields:
            if payload.name is None:
                raise HTTPException(
                    status_code=422, detail="O nome da trilha é obrigatório"
                )
            trail.name = payload.name
        if "description" in fields:
            trail.description = _clean_text(payload.description)
        if "color" in fields:
            trail.color = payload.color
        trail.modified_date = datetime.now()
        return await _trail_detail(session, trail)


@router.delete("/trails/{trail_id}")
async def delete_trail(trail_id: str) -> dict[str, Any]:
    """Exclui a trilha e todos os seus itens."""
    async with get_db_context() as session:
        repo = StudyTrailRepository(session)
        await _get_trail_or_404(repo, trail_id)
        await repo.delete(trail_id)
    logger.info(f"Trilha excluída: {trail_id}")
    return {"message": "Trilha excluída com sucesso", "id": trail_id}


@router.post("/trails/{trail_id}/items", status_code=201)
async def add_trail_item(trail_id: str, payload: TrailItemCreate) -> dict[str, Any]:
    """Adiciona uma mídia (ou sua transcrição) ao final da trilha."""
    async with get_db_context() as session:
        repo = StudyTrailRepository(session)
        trail = await _get_trail_or_404(repo, trail_id)
        if not await media_exists(session, payload.media_type, payload.media_id):
            raise _media_not_found(payload.media_type, payload.media_id)
        existing = await repo.find_item(
            trail_id, payload.media_type, payload.media_id, payload.mode
        )
        if existing is not None:
            raise HTTPException(status_code=409, detail=DUPLICATE_TRAIL_ITEM_DETAIL)
        try:
            item = await repo.add_item(
                trail_id,
                payload.media_type,
                payload.media_id,
                payload.mode,
                _clean_text(payload.note),
            )
        except IntegrityError as exc:
            raise HTTPException(
                status_code=409, detail=DUPLICATE_TRAIL_ITEM_DETAIL
            ) from exc
        trail.modified_date = datetime.now()
        media = await load_media(session, [(item.media_type, item.media_id)])
        return _item_dict(item, media.get((item.media_type, item.media_id)))


@router.put("/trails/{trail_id}/items/{item_id}")
async def update_trail_item(
    trail_id: str, item_id: str, payload: TrailItemUpdate
) -> dict[str, Any]:
    """Atualiza a anotação e/ou marca o item como concluído."""
    fields = payload.model_fields_set
    async with get_db_context() as session:
        repo = StudyTrailRepository(session)
        trail = await _get_trail_or_404(repo, trail_id)
        item = await _get_item_or_404(repo, trail_id, item_id)
        if "note" in fields:
            item.note = _clean_text(payload.note)
        if "completed" in fields and payload.completed is not None:
            if payload.completed:
                item.completed_at = item.completed_at or datetime.now()
            else:
                item.completed_at = None
        trail.modified_date = datetime.now()
        await session.flush()
        media = await load_media(session, [(item.media_type, item.media_id)])
        return _item_dict(item, media.get((item.media_type, item.media_id)))


@router.delete("/trails/{trail_id}/items/{item_id}")
async def delete_trail_item(trail_id: str, item_id: str) -> dict[str, Any]:
    """Remove um item da trilha e renumera as posições restantes."""
    async with get_db_context() as session:
        repo = StudyTrailRepository(session)
        trail = await _get_trail_or_404(repo, trail_id)
        item = await _get_item_or_404(repo, trail_id, item_id)
        await repo.delete_item(item)
        trail.modified_date = datetime.now()
    return {"message": "Item removido da trilha", "id": item_id}


@router.put("/trails/{trail_id}/order")
async def reorder_trail(trail_id: str, payload: TrailOrder) -> dict[str, Any]:
    """Reordena os itens: a lista deve conter exatamente os itens da trilha."""
    async with get_db_context() as session:
        repo = StudyTrailRepository(session)
        trail = await _get_trail_or_404(repo, trail_id)
        items = await repo.get_items(trail_id)
        by_id = {item.id: item for item in items}
        requested = payload.item_ids
        if len(requested) != len(set(requested)) or set(requested) != set(by_id):
            raise HTTPException(
                status_code=400,
                detail=(
                    "A lista deve conter exatamente os itens da trilha, "
                    "sem itens faltando, extras ou repetidos"
                ),
            )
        for position, item_id in enumerate(requested):
            by_id[item_id].position = position
        trail.modified_date = datetime.now()
        return await _trail_detail(session, trail)
