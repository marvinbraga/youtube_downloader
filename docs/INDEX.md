# YouTube Downloader - Documentation Index

## Overview

YouTube Downloader is a FastAPI-based service for downloading and streaming YouTube videos/audio with transcription support.

## Documentation Structure

### Core Documentation

| Document | Description |
|----------|-------------|
| [User manual (pt-BR)](./MANUAL.md) | Illustrated guide to using and operating the system |
| [Architecture](./ARCHITECTURE.md) | System architecture and component overview |
| [API Reference](./API.md) | Complete API endpoint documentation |
| [Database](./DATABASE.md) | Database models and repositories |
| [Services](./SERVICES.md) | Service layer documentation |

### Quick Links

- [Getting Started](#getting-started)
- [Project Structure](#project-structure)
- [API Endpoints](#api-endpoints-summary)
- [Configuration](#configuration)

---

## Getting Started

### Requirements

- Python 3.10 - 3.12
- [uv](https://docs.astral.sh/uv/) package manager

### Installation

```bash
# Install dependencies
uv sync

# Install with dev dependencies
uv sync --extra dev
```

### Configuration

Create `.env` file:

```env
SECRET_KEY=your_secret_key      # required: the app refuses to start without it (openssl rand -hex 32)
GROQ_API_KEY=your_groq_key      # optional
OPENAI_API_KEY=your_openai_key  # optional
```

### Running

```bash
uv run uvicorn app.uwtv.main:app --reload --host 0.0.0.0 --port 8000
```

### Tests and Lint

```bash
uv run pytest                       # test suite (tests/)
uv run pre-commit run --all-files   # ruff 0.9.7 (lint + format) and basic hooks
```

---

## Project Structure

```
youtube_downloader/
├── app/
│   ├── core/                    # Core utilities
│   │   └── logging.py           # Loguru configuration
│   ├── db/                      # Database layer
│   │   ├── database.py          # SQLAlchemy engine & sessions
│   │   ├── models.py            # ORM models (Audio, Video, Folder, Category, MediaCategory, StudyTrail, StudyTrailItem)
│   │   └── repositories.py      # Repository pattern
│   ├── models/                  # Pydantic models
│   │   ├── audio.py             # Audio request/response models
│   │   ├── folder.py            # Folder/album request/response models
│   │   ├── library.py           # Category and study trail request models
│   │   └── video.py             # Video request/response models
│   ├── services/                # Business logic
│   │   ├── configs.py           # Path configurations
│   │   ├── download_queue.py    # Async download queue
│   │   ├── files.py             # File streaming utilities
│   │   ├── locks.py             # Concurrency locks
│   │   ├── managers.py          # Download managers
│   │   ├── securities.py        # JWT authentication
│   │   ├── sse_manager.py       # Server-Sent Events
│   │   └── transcription/       # Transcription service
│   │       ├── parsers.py       # Whisper parsers
│   │       └── service.py       # Transcription logic
│   └── uwtv/
│       ├── library_routes.py    # APIRouter: categories and study trails
│       └── main.py              # FastAPI application
├── data/
│   └── youtube_downloader.db    # SQLite database
├── downloads/
│   ├── audio/{id}/              # Audio files
│   └── videos/{id}/             # Video files
└── web_client/                  # Frontend application
    ├── css/styles.css
    ├── js/app.js
    └── index.html
```

---

## API Endpoints Summary

### Authentication

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/auth/token` | Get JWT access token |

### Audio

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/audio/list` | List all audio files |
| POST | `/audio/download` | Start audio download |
| POST | `/audio/playlist` | Download a playlist as an album |
| GET | `/audio/download-status/{id}` | Get download progress |
| GET | `/audio/stream/{id}` | Stream audio file (header or `?token=`, HTTP Range) |
| GET | `/audio/check_exists` | Check if audio exists |
| DELETE | `/audio/{id}` | Delete audio file |
| PUT | `/audio/{id}/folder` | Move audio to a folder |
| POST | `/audio/{id}/played` | Register a playback |

### Video

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/videos` | List available videos |
| GET | `/video/list-downloads` | List downloaded videos |
| POST | `/video/download` | Start video download |
| POST | `/video/playlist` | Download a playlist as a collection |
| GET | `/video/download-status/{id}` | Get download progress |
| GET | `/video/stream/{id}` | Stream video file (header or `?token=`, HTTP Range) |
| DELETE | `/video/{id}` | Delete video file |
| PUT | `/video/{id}/folder` | Move video to a folder |
| POST | `/video/{id}/played` | Register a playback |

### Transcription

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/audio/transcribe` | Start transcription |
| GET | `/audio/transcription/{id}` | Get transcription file |
| GET | `/audio/transcription_status/{id}` | Get transcription status |
| DELETE | `/audio/transcription/{id}` | Delete transcription |
| GET | `/transcription/search` | Search inside transcriptions |

### Folders and Albums

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET / POST | `/folders` | List (tree or flat) / create folders (`kind: "playlist"` creates an empty video collection) |
| GET | `/folders/root` | Root folders |
| GET / PUT / DELETE | `/folders/{id}` | Get / update / delete a folder |
| GET | `/folders/{id}/children` | Subfolders |
| GET | `/folders/{id}/items` | Audios and videos of a folder |
| GET | `/folders/{id}/path` | Breadcrumb |
| GET | `/folders/root/items` | Audios and videos not in any folder |
| PUT | `/folders/bulk-move` | Move several items to one folder |
| GET | `/albums` | List albums |
| GET | `/albums/{id}` | Album with tracks |
| POST | `/albums/{id}/refresh-artists` | Fill missing track artists |

### Statistics

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/stats/most-played` | Most played audios and videos |

### Categories

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET / POST | `/categories` | List / create categories |
| PUT / DELETE | `/categories/{id}` | Update / delete a category |
| GET | `/categories/assignments` | Category IDs per media |
| PUT | `/categories/assign/{media_type}/{media_id}` | Replace a media's categories |
| GET | `/categories/by-folder` | Category summary per folder |

### Study Trails

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET / POST | `/trails` | List (optional `media_type` + `media_id`) / create trails |
| GET / PUT / DELETE | `/trails/{id}` | Get / update / delete a trail |
| POST | `/trails/{id}/items` | Add an item (media or transcription) |
| PUT / DELETE | `/trails/{id}/items/{item_id}` | Update note/done flag / remove an item |
| PUT | `/trails/{id}/order` | Reorder items |

### Download Queue

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/downloads/queue/status` | Queue status |
| GET | `/downloads/queue/tasks` | List tasks |
| POST | `/downloads/queue/cancel/{id}` | Cancel task |
| POST | `/downloads/queue/retry/{id}` | Retry failed task |
| DELETE | `/downloads/queue/cleanup` | Remove old finished tasks |

### Events

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/audio/download-events` | SSE for download progress |

---

## Key Components

### Classes

| Class | Location | Description |
|-------|----------|-------------|
| `AudioDownloadManager` | `services/managers.py` | Audio download management |
| `VideoDownloadManager` | `services/managers.py` | Video download management |
| `VideoStreamManager` | `services/managers.py` | YouTube video streaming |
| `DownloadQueue` | `services/download_queue.py` | Async download queue |
| `SSEManager` | `services/sse_manager.py` | Server-Sent Events |
| `TranscriptionService` | `services/transcription/service.py` | Audio transcription |
| `AudioRepository` | `db/repositories.py` | Audio database operations |
| `VideoRepository` | `db/repositories.py` | Video database operations |
| `FolderRepository` | `db/repositories.py` | Folder/album database operations |
| `CategoryRepository` | `db/repositories.py` | Categories and assignments |
| `StudyTrailRepository` | `db/repositories.py` | Study trails and items |

### Database Models

| Model | Table | Description |
|-------|-------|-------------|
| `Audio` | `audios` | Audio file metadata |
| `Video` | `videos` | Video file metadata |
| `Folder` | `folders` | Folders, albums and collections |
| `Category` | `categories` | Categories (tags) |
| `MediaCategory` | `media_categories` | Category ↔ media assignments |
| `StudyTrail` | `study_trails` | Study trails |
| `StudyTrailItem` | `study_trail_items` | Study trail items |

### Transcription Providers

| Provider | Description |
|----------|-------------|
| `groq` | Groq Whisper API (fast) |
| `openai` | OpenAI Whisper API |
| `fast` | FasterWhisper (local) |
| `local` | Local Whisper model |

---

## Technologies

- **FastAPI** - Web framework
- **yt-dlp** - YouTube download
- **SQLAlchemy** + **aiosqlite** - Database ORM
- **SSE-Starlette** - Server-Sent Events
- **Groq/OpenAI** - Transcription APIs
- **PyJWT** - JWT authentication
- **Loguru** - Logging
- **Pydantic** - Data validation

---

## License

MIT
