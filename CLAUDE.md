# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

YouTube Downloader is a FastAPI-based service for downloading and streaming YouTube videos/audio with transcription support. It uses yt-dlp for downloads, SSE for real-time progress updates, SQLite for data persistence, and integrates with Groq/OpenAI for audio transcription.

## Commands

```bash
# Install dependencies
uv sync

# Install with dev dependencies
uv sync --extra dev

# Run the server (requires SECRET_KEY in the environment/.env)
uv run uvicorn app.uwtv.main:app --reload --host 0.0.0.0 --port 8000

# Run the tests
uv run pytest

# Lint/format (pre-commit runs ruff 0.9.7: ruff --fix + ruff-format)
uv run pre-commit run --all-files
```

## Architecture

### Core Components

- **`app/uwtv/main.py`** - FastAPI application with the core endpoints (auth, video/audio streaming, download queue, transcription, folders, albums, play counts); includes the library router
- **`app/uwtv/library_routes.py`** - `APIRouter` for categories (`/categories...`) and study trails (`/trails...`); must not import from `app.uwtv.main`
- **`app/models/library.py`** - Pydantic request models for categories and study trails
- **`app/services/managers.py`** - `VideoStreamManager` (YouTube streaming) and `AudioDownloadManager` (download + metadata management)
- **`app/services/download_queue.py`** - Async download queue with priority, retry logic, and SSE callbacks
- **`app/services/sse_manager.py`** - Server-Sent Events for real-time download progress
- **`app/services/transcription/service.py`** - Audio transcription using Groq/OpenAI providers

### Database Layer (SQLite)

- **`app/db/database.py`** - SQLAlchemy async engine, session factory, and migration from JSON
- **`app/db/models.py`** - SQLAlchemy models (`Audio`, `Video`, `Folder`, `Category`, `MediaCategory`, `StudyTrail`, `StudyTrailItem`)
- **`app/db/repositories.py`** - Repository pattern for database operations (`AudioRepository`, `VideoRepository`, `FolderRepository`, `CategoryRepository`, `StudyTrailRepository`)

The database is initialized on application startup via `lifespan` context manager: `create_all` creates missing tables, then idempotent `_add_column_if_missing` migrations add new columns. If `data/audios.json` exists and the database is empty, data is automatically migrated.

Categories and trail items reference media by `(media_type, media_id)` (`media_id` = DB primary key) with no FK, and SQLite foreign keys are not enforced: any code path that deletes an `Audio`/`Video` row must go through `AudioRepository.delete`/`VideoRepository.delete` (which call `delete_media_links`).

### Data Flow

1. Audio downloads are registered first (status: "downloading"), then processed via background queue
2. Download progress is broadcast via SSE to connected clients
3. Metadata is persisted to SQLite (`data/youtube_downloader.db`)
4. Audio files are stored in `downloads/audio/{youtube_id}/`

### Key Patterns

- JWT authentication for all endpoints (see `app/services/securities.py`); media streams (`verify_stream_token`) and the SSE feed also accept `?token=`
- Pydantic models for request/response validation (`app/models/`)
- Async processing with `BackgroundTasks` and custom download queue
- yt-dlp runs in executor to avoid blocking event loop
- Repository pattern for database operations

### Configuration

- `app/services/configs.py` - Directory paths (DATA_DIR, DOWNLOADS_DIR, AUDIO_DIR)
- Environment variables for secrets (`SECRET_KEY` — required, the app refuses to start without it; optional `AUTHORIZED_CLIENTS`; API keys for transcription)
- Database: `data/youtube_downloader.db` (SQLite)
