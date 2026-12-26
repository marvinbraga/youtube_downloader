# app/db/models.py
from datetime import datetime
from typing import Optional, List
import uuid

from sqlalchemy import (
    String,
    Integer,
    DateTime,
    Text,
    Float,
    ForeignKey,
    CheckConstraint,
    Index,
    UniqueConstraint,
    func,
    inspect as sa_inspect,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


# Storage backend domain. The DB column is free VARCHAR(20) — SQLite cannot add
# CHECK constraints via ALTER TABLE, so the constraint below only applies when
# the table is created from scratch via Base.metadata.create_all. For
# pre-existing tables (any production DB that ran a prior version of this app),
# enforcement is application-level: anything that writes ``storage_backend``
# must validate against ``STORAGE_BACKENDS`` first.
STORAGE_BACKENDS: tuple[str, ...] = ("local", "s3")


def is_valid_storage_backend(value: str) -> bool:
    return value in STORAGE_BACKENDS


# Library associations (categories, study trails) are keyed by
# ``(media_type, media_id)`` because audio and video ids can collide.
MEDIA_TYPES: tuple[str, ...] = ("audio", "video")
TRAIL_ITEM_MODES: tuple[str, ...] = ("media", "transcription")


class Base(DeclarativeBase):
    pass


class Folder(Base):
    """Modelo SQLAlchemy para pastas de organização"""

    __tablename__ = "folders"

    id: Mapped[str] = mapped_column(
        String(100), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    parent_id: Mapped[Optional[str]] = mapped_column(
        String(100), ForeignKey("folders.id"), nullable=True, index=True
    )
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    color: Mapped[Optional[str]] = mapped_column(
        String(20), nullable=True
    )  # Para UI (ex: "#FF5733")
    icon: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True
    )  # Para UI (ex: "folder", "star")
    # kind: "folder" | "playlist" | "album" — album = music playlist (audio)
    kind: Mapped[str] = mapped_column(
        String(20), nullable=False, default="folder", index=True
    )
    source_url: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    external_playlist_id: Mapped[Optional[str]] = mapped_column(
        String(100), nullable=True, index=True
    )
    cover_url: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    artist: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    created_date: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.now
    )
    modified_date: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.now
    )

    # Relacionamentos
    parent: Mapped[Optional["Folder"]] = relationship(
        "Folder", remote_side=[id], back_populates="children", foreign_keys=[parent_id]
    )
    children: Mapped[List["Folder"]] = relationship(
        "Folder", back_populates="parent", foreign_keys=[parent_id]
    )
    audios: Mapped[List["Audio"]] = relationship("Audio", back_populates="folder")
    videos: Mapped[List["Video"]] = relationship("Video", back_populates="folder")

    def to_dict(
        self, include_children: bool = False, include_items: bool = False
    ) -> dict:
        """Converte o modelo para dicionário"""
        result = {
            "id": self.id,
            "name": self.name,
            "parent_id": self.parent_id,
            "description": self.description,
            "color": self.color,
            "icon": self.icon,
            "kind": self.kind or "folder",
            "source_url": self.source_url,
            "external_playlist_id": self.external_playlist_id,
            "cover_url": self.cover_url,
            "artist": self.artist,
            "created_date": self.created_date.isoformat()
            if self.created_date
            else None,
            "modified_date": self.modified_date.isoformat()
            if self.modified_date
            else None,
        }
        if include_children:
            result["children"] = [
                child.to_dict(include_children=True) for child in self.children
            ]
        if include_items:
            result["audios"] = [audio.to_dict() for audio in self.audios]
            result["videos"] = [video.to_dict() for video in self.videos]
            result["item_count"] = len(self.audios) + len(self.videos)
        return result


class Audio(Base):
    """Modelo SQLAlchemy para áudios"""

    __tablename__ = "audios"
    __table_args__ = (
        CheckConstraint(
            "storage_backend IN ('local', 's3')",
            name="ck_audios_storage_backend",
        ),
    )

    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    source: Mapped[str] = mapped_column(
        String(50), nullable=False, default="youtube", index=True
    )
    external_id: Mapped[Optional[str]] = mapped_column(
        String(100), nullable=True, index=True
    )
    youtube_id: Mapped[Optional[str]] = mapped_column(
        String(100), nullable=True, index=True
    )
    url: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    path: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    directory: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    format: Mapped[str] = mapped_column(String(20), nullable=False, default="m4a")
    filesize: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Storage backend (Strategy pattern: 'local' | 's3'). Domain enforced by
    # CheckConstraint in __table_args__ (fresh tables only) + STORAGE_BACKENDS
    # tuple for application-level validation on existing rows.
    storage_backend: Mapped[str] = mapped_column(
        String(20), nullable=False, default="local", index=True
    )
    # TODO(review): if a cleanup job ever queries by s3_key prefix, add an index.
    # Today the only access path is row PK -> read s3_key, so no index is
    # justified. (code-reviewer, 2026-05-13, Severity: Low)
    s3_key: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)

    # Status de download
    download_status: Mapped[str] = mapped_column(
        String(50), nullable=False, default="pending"
    )
    download_progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    download_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Status de transcrição
    transcription_status: Mapped[str] = mapped_column(
        String(50), nullable=False, default="none"
    )
    transcription_path: Mapped[str] = mapped_column(
        String(1000), nullable=False, default=""
    )
    transcription_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Pedido que colocou o item na fila; usado para restaurá-la após um restart.
    # Uso interno: fora do to_dict.
    transcription_provider: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True
    )
    transcription_language: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True
    )
    transcription_queued_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, nullable=True
    )

    # Organização
    folder_id: Mapped[Optional[str]] = mapped_column(
        String(100), ForeignKey("folders.id"), nullable=True, index=True
    )
    folder: Mapped[Optional["Folder"]] = relationship("Folder", back_populates="audios")
    track_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    artist: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    # Estatísticas de reprodução ("mais ouvidos/assistidos")
    play_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    last_played_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    # Metadados
    keywords: Mapped[str] = mapped_column(
        Text, nullable=False, default=""
    )  # JSON serializado
    created_date: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.now
    )
    modified_date: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.now
    )

    def to_dict(self) -> dict:
        """Converte o modelo para dicionário"""
        import json

        return {
            "id": self.id,
            "title": self.title,
            "name": self.name,
            "youtube_id": self.youtube_id,
            "source": self.source,
            "external_id": self.external_id,
            "url": self.url,
            "path": self.path,
            "directory": self.directory,
            "format": self.format,
            "filesize": self.filesize,
            "storage_backend": self.storage_backend,
            "s3_key": self.s3_key,
            "download_status": self.download_status,
            "download_progress": self.download_progress,
            "download_error": self.download_error,
            "transcription_status": self.transcription_status,
            "transcription_path": self.transcription_path,
            "transcription_error": self.transcription_error,
            "folder_id": self.folder_id,
            "track_number": self.track_number,
            "artist": self.artist,
            "keywords": json.loads(self.keywords) if self.keywords else [],
            "play_count": self.play_count or 0,
            "last_played_at": self.last_played_at.isoformat()
            if self.last_played_at
            else None,
            "created_date": self.created_date.isoformat()
            if self.created_date
            else None,
            "modified_date": self.modified_date.isoformat()
            if self.modified_date
            else None,
        }


class Video(Base):
    """Modelo SQLAlchemy para vídeos"""

    __tablename__ = "videos"
    __table_args__ = (
        CheckConstraint(
            "storage_backend IN ('local', 's3')",
            name="ck_videos_storage_backend",
        ),
    )

    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    external_id: Mapped[Optional[str]] = mapped_column(
        String(100), nullable=True, index=True
    )
    youtube_id: Mapped[Optional[str]] = mapped_column(
        String(100), nullable=True, index=True
    )
    url: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    path: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    directory: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    format: Mapped[str] = mapped_column(String(20), nullable=False, default="mp4")
    filesize: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    resolution: Mapped[str] = mapped_column(String(20), nullable=False, default="")

    # Storage backend (Strategy pattern: 'local' | 's3'). Domain enforced by
    # CheckConstraint in __table_args__ (fresh tables only) + STORAGE_BACKENDS
    # tuple for application-level validation on existing rows.
    storage_backend: Mapped[str] = mapped_column(
        String(20), nullable=False, default="local", index=True
    )
    # TODO(review): if a cleanup job ever queries by s3_key prefix, add an index.
    # Today the only access path is row PK -> read s3_key, so no index is
    # justified. (code-reviewer, 2026-05-13, Severity: Low)
    s3_key: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)

    # Status de download
    download_status: Mapped[str] = mapped_column(
        String(50), nullable=False, default="pending"
    )
    download_progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    download_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Status de transcrição
    transcription_status: Mapped[str] = mapped_column(
        String(50), nullable=False, default="none"
    )
    transcription_path: Mapped[Optional[str]] = mapped_column(
        String(1000), nullable=True
    )
    transcription_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Pedido que colocou o item na fila; usado para restaurá-la após um restart.
    # Uso interno: fora do to_dict.
    transcription_provider: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True
    )
    transcription_language: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True
    )
    transcription_queued_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, nullable=True
    )

    # Organização
    folder_id: Mapped[Optional[str]] = mapped_column(
        String(100), ForeignKey("folders.id"), nullable=True, index=True
    )
    folder: Mapped[Optional["Folder"]] = relationship("Folder", back_populates="videos")
    track_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    # Estatísticas de reprodução ("mais ouvidos/assistidos")
    play_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    last_played_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    # Metadados
    source: Mapped[str] = mapped_column(
        String(50), nullable=False, default="youtube", index=True
    )
    created_date: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.now
    )
    modified_date: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.now
    )

    def to_dict(self) -> dict:
        """Converte o modelo para dicionário. Never lazy-loads ``folder``."""
        folder_name = None
        folder_kind = None
        folder_cover_url = None
        folder = sa_inspect(self).dict.get("folder")
        if folder is not None:
            folder_name = folder.name
            folder_kind = folder.kind or "folder"
            folder_cover_url = folder.cover_url
        return {
            "id": self.id,
            "title": self.title,
            "name": self.name,
            "youtube_id": self.youtube_id,
            "external_id": self.external_id,
            "url": self.url,
            "path": self.path,
            "directory": self.directory,
            "format": self.format,
            "filesize": self.filesize,
            "duration": self.duration,
            "resolution": self.resolution,
            "storage_backend": self.storage_backend,
            "s3_key": self.s3_key,
            "download_status": self.download_status,
            "download_progress": self.download_progress,
            "download_error": self.download_error,
            "transcription_status": self.transcription_status,
            "transcription_path": self.transcription_path,
            "transcription_error": self.transcription_error,
            "folder_id": self.folder_id,
            "track_number": self.track_number,
            "folder_name": folder_name,
            "folder_kind": folder_kind,
            "folder_cover_url": folder_cover_url,
            "source": self.source,
            "play_count": self.play_count or 0,
            "last_played_at": self.last_played_at.isoformat()
            if self.last_played_at
            else None,
            "created_date": self.created_date.isoformat()
            if self.created_date
            else None,
            "modified_date": self.modified_date.isoformat()
            if self.modified_date
            else None,
        }


class Category(Base):
    """User-defined category (tag) applied to audios and videos."""

    __tablename__ = "categories"

    id: Mapped[str] = mapped_column(
        String(100), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    color: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    created_date: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.now
    )


# Backstop for the case-insensitive uniqueness enforced in code. SQLite's
# lower() only folds ASCII, so the application check (casefold) is stricter.
Index("uq_categories_name_lower", func.lower(Category.name), unique=True)


class MediaCategory(Base):
    """Association between a category and one audio/video."""

    __tablename__ = "media_categories"
    __table_args__ = (
        CheckConstraint(
            "media_type IN ('audio', 'video')",
            name="ck_media_categories_media_type",
        ),
        Index("ix_media_categories_media", "media_type", "media_id"),
    )

    category_id: Mapped[str] = mapped_column(
        String(100), ForeignKey("categories.id"), primary_key=True, index=True
    )
    media_type: Mapped[str] = mapped_column(String(10), primary_key=True)
    media_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    created_date: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.now
    )


class StudyTrail(Base):
    """Ordered study track ("trilha") of audios, videos and transcriptions."""

    __tablename__ = "study_trails"

    id: Mapped[str] = mapped_column(
        String(100), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    color: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    created_date: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.now
    )
    modified_date: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.now
    )


class StudyTrailItem(Base):
    """One step of a study trail: a media or its transcription."""

    __tablename__ = "study_trail_items"
    __table_args__ = (
        CheckConstraint(
            "media_type IN ('audio', 'video')",
            name="ck_study_trail_items_media_type",
        ),
        CheckConstraint(
            "mode IN ('media', 'transcription')",
            name="ck_study_trail_items_mode",
        ),
        UniqueConstraint(
            "trail_id",
            "media_type",
            "media_id",
            "mode",
            name="uq_study_trail_items_media_mode",
        ),
        Index("ix_study_trail_items_media", "media_type", "media_id"),
    )

    id: Mapped[str] = mapped_column(
        String(100), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    trail_id: Mapped[str] = mapped_column(
        String(100), ForeignKey("study_trails.id"), nullable=False, index=True
    )
    media_type: Mapped[str] = mapped_column(String(10), nullable=False)
    media_id: Mapped[str] = mapped_column(String(100), nullable=False)
    mode: Mapped[str] = mapped_column(String(20), nullable=False, default="media")
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_date: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.now
    )
