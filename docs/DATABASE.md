# Database Documentation

Complete database layer documentation for YouTube Downloader.

## Overview

The application uses SQLite with SQLAlchemy async ORM for data persistence. The database stores metadata about downloaded audio and video files, their organization (folders, albums, collections), play statistics, categories and study trails.

| Table | Model | Purpose |
|-------|-------|---------|
| `audios` | `Audio` | Audio file metadata |
| `videos` | `Video` | Video file metadata |
| `folders` | `Folder` | Folders, albums (`kind = "album"`) and video collections (`kind = "playlist"`) |
| `categories` | `Category` | User-defined categories (tags) |
| `media_categories` | `MediaCategory` | Category ↔ audio/video assignments |
| `study_trails` | `StudyTrail` | Study trails ("trilhas") |
| `study_trail_items` | `StudyTrailItem` | Ordered items of a study trail |

### Media references and foreign keys

Categories and study trails reference media by the pair `(media_type, media_id)`, where `media_type` is `audio` or `video` and `media_id` is the media's primary key (`audios.id` / `videos.id`). The pair is needed because an audio and a video can share the same ID. There is no database foreign key from these tables to `audios`/`videos`.

SQLite runs **without** `PRAGMA foreign_keys`, so no foreign key is enforced and nothing cascades. Cleanup is explicit in code:

- `AudioRepository.delete` and `VideoRepository.delete` call `delete_media_links()` in the same session. It removes the media's `media_categories` rows and `study_trail_items` rows, renumbers the affected trails' item positions and updates their `modified_date`.
- `CategoryRepository.delete` removes the category's `media_categories` rows first.
- `StudyTrailRepository.delete` removes the trail's `study_trail_items` rows first.

Queries that count or list assignments (`media_counts`, `assignments`, trail category summaries) also filter out rows whose media no longer exists.

## Database Configuration

### Location

```
data/youtube_downloader.db
```

### Connection

```python
# app/db/database.py
DATABASE_URL = "sqlite+aiosqlite:///data/youtube_downloader.db"

engine = create_async_engine(
    DATABASE_URL,
    echo=False,
    connect_args={"check_same_thread": False}
)
```

---

## Models

### Audio Model

Stores metadata for downloaded audio files.

**Table:** `audios`

```python
class Audio(Base):
    __tablename__ = "audios"
```

**Columns:**

| Column | Type | Description | Default |
|--------|------|-------------|---------|
| `id` | String(100) | Primary key | - |
| `title` | String(500) | Audio title | - |
| `name` | String(500) | Display name | - |
| `youtube_id` | String(100) | YouTube video ID | null |
| `url` | String(1000) | Source URL | null |
| `path` | String(1000) | File path | "" |
| `directory` | String(1000) | Directory path | "" |
| `format` | String(20) | Audio format | "m4a" |
| `filesize` | Integer | File size in bytes | 0 |
| `download_status` | String(50) | Download state | "pending" |
| `download_progress` | Integer | Progress percentage | 0 |
| `download_error` | Text | Error message | null |
| `transcription_status` | String(50) | Transcription state | "none" |
| `transcription_path` | String(1000) | Transcription file path | "" |
| `transcription_error` | Text | Short reason of the last transcription failure; null unless the status is `error` | null |
| `transcription_provider` | String(50) | Provider of the last submission; written together with status `queued` (not in `to_dict`) | null |
| `transcription_language` | String(50) | Language of the last submission; written together with status `queued` (not in `to_dict`) | null |
| `transcription_queued_at` | DateTime | When the item was submitted; restores the queue order after a restart (not in `to_dict`) | null |
| `source` | String(50) | Source platform (`youtube`, `instagram`) | "youtube" |
| `external_id` | String(100) | ID on the source platform | null |
| `storage_backend` | String(20) | `local` or `s3` | "local" |
| `s3_key` | String(1000) | Object key when stored in S3 | null |
| `folder_id` | String(100) | Folder/album (`folders.id`), null = root | null |
| `track_number` | Integer | Track order inside an album (1-based) | null |
| `artist` | String(500) | Track artist | null |
| `play_count` | Integer | Number of playbacks | 0 |
| `last_played_at` | DateTime | Last playback | null |
| `keywords` | Text | JSON serialized keywords | "" |
| `created_date` | DateTime | Creation timestamp | now() |
| `modified_date` | DateTime | Last modification | now() |

**Status Values:**

- `download_status`: `pending`, `downloading`, `ready`, `error`
- `transcription_status`: `none`, `queued`, `started`, `ended`, `error`

**Methods:**

```python
def to_dict(self) -> dict:
    """Converts model to dictionary for JSON serialization"""
```

---

### Video Model

Stores metadata for downloaded video files.

**Table:** `videos`

```python
class Video(Base):
    __tablename__ = "videos"
```

**Columns:**

| Column | Type | Description | Default |
|--------|------|-------------|---------|
| `id` | String(100) | Primary key | - |
| `title` | String(500) | Video title | - |
| `name` | String(500) | Display name | - |
| `youtube_id` | String(100) | YouTube video ID | null |
| `url` | String(1000) | Source URL | null |
| `path` | String(1000) | File path | "" |
| `directory` | String(1000) | Directory path | "" |
| `format` | String(20) | Video format | "mp4" |
| `filesize` | Integer | File size in bytes | 0 |
| `duration` | Float | Duration in seconds | null |
| `resolution` | String(20) | Video resolution | "" |
| `download_status` | String(50) | Download state | "pending" |
| `download_progress` | Integer | Progress percentage | 0 |
| `download_error` | Text | Error message | null |
| `transcription_status` | String(50) | Transcription state | "none" |
| `transcription_path` | String(1000) | Transcription file path | null |
| `transcription_error` | Text | Short reason of the last transcription failure; null unless the status is `error` | null |
| `transcription_provider` | String(50) | Provider of the last submission; written together with status `queued` (not in `to_dict`) | null |
| `transcription_language` | String(50) | Language of the last submission; written together with status `queued` (not in `to_dict`) | null |
| `transcription_queued_at` | DateTime | When the item was submitted; restores the queue order after a restart (not in `to_dict`) | null |
| `external_id` | String(100) | ID on the source platform | null |
| `storage_backend` | String(20) | `local` or `s3` | "local" |
| `s3_key` | String(1000) | Object key when stored in S3 | null |
| `folder_id` | String(100) | Folder/collection (`folders.id`), null = root | null |
| `track_number` | Integer | Episode order inside a collection (1-based) | null |
| `play_count` | Integer | Number of playbacks | 0 |
| `last_played_at` | DateTime | Last playback | null |
| `source` | String(50) | Video source | "youtube" |
| `created_date` | DateTime | Creation timestamp | now() |
| `modified_date` | DateTime | Last modification | now() |

**Status Values:**

- `download_status`: `pending`, `downloading`, `ready`, `error`
- `transcription_status`: `none`, `queued`, `started`, `ended`, `error`

**Methods:**

```python
def to_dict(self) -> dict:
    """Converts model to dictionary for JSON serialization.

    Also returns folder_name, folder_kind and folder_cover_url when the
    folder relationship is already loaded (never lazy-loads it).
    """
```

---

### Folder Model

Folders organize audios and videos in a tree. The same table stores albums and video collections.

**Table:** `folders`

**Columns:**

| Column | Type | Description | Default |
|--------|------|-------------|---------|
| `id` | String(100) | Primary key | uuid4 |
| `name` | String(255) | Folder name | - |
| `parent_id` | String(100) | Parent folder (`folders.id`), null = root | null |
| `description` | Text | Description | null |
| `color` | String(20) | UI color (e.g. `#FF5733`) | null |
| `icon` | String(50) | UI icon | null |
| `kind` | String(20) | `folder`, `album` (audio playlist) or `playlist` (video collection) | "folder" |
| `source_url` | String(1000) | Playlist URL the folder was created from | null |
| `external_playlist_id` | String(100) | Playlist ID on the source platform | null |
| `cover_url` | String(1000) | Cover image URL | null |
| `artist` | String(500) | Album artist (majority of track artists) | null |
| `created_date` | DateTime | Creation timestamp | now() |
| `modified_date` | DateTime | Last modification | now() |

`POST /audio/playlist` creates `kind = "album"` folders and `POST /video/playlist` creates `kind = "playlist"` folders.

---

### Category Model

User-defined category (tag) applied to audios and videos.

**Table:** `categories`

| Column | Type | Description | Default |
|--------|------|-------------|---------|
| `id` | String(100) | Primary key | uuid4 |
| `name` | String(60) | Category name | - |
| `color` | String(20) | UI color | null |
| `created_date` | DateTime | Creation timestamp | now() |

Names are unique case-insensitively. The application checks this with Python `casefold()` (Unicode-aware); the unique index `uq_categories_name_lower` on `lower(name)` is a backstop (SQLite `lower()` only folds ASCII).

### MediaCategory Model

Association between one category and one audio/video.

**Table:** `media_categories`

| Column | Type | Description | Default |
|--------|------|-------------|---------|
| `category_id` | String(100) | `categories.id` (primary key part) | - |
| `media_type` | String(10) | `audio` or `video` (primary key part) | - |
| `media_id` | String(100) | Media primary key (primary key part) | - |
| `created_date` | DateTime | Assignment timestamp | now() |

---

### StudyTrail Model

Ordered study track ("trilha") of audios, videos and transcriptions.

**Table:** `study_trails`

| Column | Type | Description | Default |
|--------|------|-------------|---------|
| `id` | String(100) | Primary key | uuid4 |
| `name` | String(120) | Trail name | - |
| `description` | Text | Description | null |
| `color` | String(20) | UI color | null |
| `created_date` | DateTime | Creation timestamp | now() |
| `modified_date` | DateTime | Last change (updated when items change) | now() |

### StudyTrailItem Model

One step of a study trail: a media or its transcription.

**Table:** `study_trail_items`

| Column | Type | Description | Default |
|--------|------|-------------|---------|
| `id` | String(100) | Primary key | uuid4 |
| `trail_id` | String(100) | `study_trails.id` | - |
| `media_type` | String(10) | `audio` or `video` | - |
| `media_id` | String(100) | Media primary key | - |
| `mode` | String(20) | `media` or `transcription` | "media" |
| `position` | Integer | 0-based order inside the trail | - |
| `note` | Text | User note | null |
| `completed_at` | DateTime | When the item was marked done, null = not done | null |
| `created_date` | DateTime | Creation timestamp | now() |

The unique constraint `uq_study_trail_items_media_mode` on `(trail_id, media_type, media_id, mode)` allows the same media at most once per mode in a trail.

---

## Repositories

Repository pattern implementation for database operations.

### AudioRepository

```python
class AudioRepository:
    def __init__(self, session: AsyncSession):
        self.session = session
```

**Methods:**

| Method | Parameters | Returns | Description |
|--------|------------|---------|-------------|
| `get_by_id` | `audio_id: str` | `Optional[Audio]` | Find by primary key |
| `get_by_youtube_id` | `youtube_id: str` | `Optional[Audio]` | Find by YouTube ID |
| `get_all` | `order_by_date: bool = True` | `List[Audio]` | List all audios |
| `get_by_status` | `status: str` | `List[Audio]` | Filter by download status |
| `create` | `audio: Audio` | `Audio` | Create new audio |
| `update` | `audio_id: str, **kwargs` | `Optional[Audio]` | Update audio fields |
| `delete` | `audio_id: str` | `bool` | Delete audio, its category assignments and its trail items (`delete_media_links`) |
| `update_download_status` | `audio_id, status, progress, error` | `Optional[Audio]` | Update download state |
| `update_transcription_status` | `audio_id, status, path=None, error=None, *, provider=None, language=None` | `Optional[Audio]` | Update transcription state; `error` is stored only with status `error` and cleared otherwise; `provider`, `language` and `transcription_queued_at` are written only with status `queued`, in the same `UPDATE` |
| `complete_download` | `audio_id, path, directory, filesize` | `Optional[Audio]` | Mark download complete |
| `search_by_keyword` | `keyword: str` | `List[Audio]` | Search by title/keywords |
| `get_by_external_id` | `external_id, source=None` | `Optional[Audio]` | Find by source-platform ID |
| `get_by_transcription_status` | `statuses: List[str]` | `List[Audio]` | Filter by transcription status |
| `update_folder` | `audio_id, folder_id` | `Optional[Audio]` | Move to a folder (`None` = root) |
| `get_by_folder` | `folder_id: Optional[str]` | `List[Audio]` | Items of a folder (`None` = root), ordered by `track_number` (nulls last), then `created_date` |
| `register_play` | `audio_id: str` | `Optional[Audio]` | Atomically increment `play_count` and set `last_played_at` (does not touch `modified_date`) |
| `get_most_played` | `limit: int` | `List[Audio]` | `play_count > 0`, ordered by `play_count` then `last_played_at` desc |

**Usage Example:**

```python
from app.db.database import get_db_context
from app.db.repositories import AudioRepository

async with get_db_context() as session:
    repo = AudioRepository(session)

    # Get all audios
    audios = await repo.get_all()

    # Find by YouTube ID
    audio = await repo.get_by_youtube_id("dQw4w9WgXcQ")

    # Update download progress
    await repo.update_download_status(
        audio_id="abc123",
        status="downloading",
        progress=50
    )

    # Complete download
    await repo.complete_download(
        audio_id="abc123",
        path="audio/abc123/song.m4a",
        directory="audio/abc123",
        filesize=15000000
    )
```

---

### VideoRepository

```python
class VideoRepository:
    def __init__(self, session: AsyncSession):
        self.session = session
```

**Methods:**

| Method | Parameters | Returns | Description |
|--------|------------|---------|-------------|
| `get_by_id` | `video_id: str` | `Optional[Video]` | Find by primary key |
| `get_by_youtube_id` | `youtube_id: str` | `Optional[Video]` | Find by YouTube ID |
| `get_all` | `order_by_date: bool = True` | `List[Video]` | List all videos |
| `get_by_status` | `status: str` | `List[Video]` | Filter by download status |
| `create` | `video: Video` | `Video` | Create new video |
| `update` | `video_id: str, **kwargs` | `Optional[Video]` | Update video fields |
| `delete` | `video_id: str` | `bool` | Delete video, its category assignments and its trail items (`delete_media_links`) |
| `update_download_status` | `video_id, status, progress, error` | `Optional[Video]` | Update download state |
| `complete_download` | `video_id, path, directory, filesize, duration, resolution` | `Optional[Video]` | Mark download complete |
| `get_by_external_id` | `external_id, source=None` | `Optional[Video]` | Find by source-platform ID |
| `get_by_transcription_status` | `statuses: List[str]` | `List[Video]` | Filter by transcription status |
| `update_transcription_status` | `video_id, status, path=None, error=None, *, provider=None, language=None` | `Optional[Video]` | Update transcription state; `error` is stored only with status `error` and cleared otherwise; `provider`, `language` and `transcription_queued_at` are written only with status `queued`, in the same `UPDATE` |
| `update_folder` | `video_id, folder_id` | `Optional[Video]` | Move to a folder (`None` = root) |
| `get_by_folder` | `folder_id: Optional[str]` | `List[Video]` | Items of a folder (`None` = root), ordered by `track_number` (nulls last), then `created_date`; loads `folder` |
| `register_play` | `video_id: str` | `Optional[Video]` | Atomically increment `play_count` and set `last_played_at` (does not touch `modified_date`) |
| `get_most_played` | `limit: int` | `List[Video]` | `play_count > 0`, ordered by `play_count` then `last_played_at` desc |

**Usage Example:**

```python
from app.db.database import get_db_context
from app.db.repositories import VideoRepository

async with get_db_context() as session:
    repo = VideoRepository(session)

    # Get all videos
    videos = await repo.get_all()

    # Find by YouTube ID
    video = await repo.get_by_youtube_id("dQw4w9WgXcQ")

    # Complete download with metadata
    await repo.complete_download(
        video_id="abc123",
        path="videos/abc123/video.mp4",
        directory="videos/abc123",
        filesize=500000000,
        duration=180.5,
        resolution="1080p"
    )
```

---

### FolderRepository

| Method | Parameters | Returns | Description |
|--------|------------|---------|-------------|
| `get_by_id` | `folder_id: str` | `Optional[Folder]` | Find by primary key |
| `get_all` | `order_by_name: bool = True` | `List[Folder]` | List all folders |
| `get_root_folders` | - | `List[Folder]` | Folders without parent |
| `get_children` | `folder_id: str` | `List[Folder]` | Direct subfolders |
| `create` | `folder: Folder` | `Folder` | Create folder |
| `update` | `folder_id: str, **kwargs` | `Optional[Folder]` | Update folder fields |
| `delete` | `folder_id: str` | `bool` | Delete folder |
| `get_path` | `folder_id: str` | `List[Folder]` | Path from the root to the folder |
| `has_children` | `folder_id: str` | `bool` | Has subfolders |
| `has_items` | `folder_id: str` | `bool` | Has audios or videos |
| `count_items` | `folder_id: str` | `dict` | `{"audios", "videos", "total"}` |
| `get_albums` | - | `List[Folder]` | Folders with `kind = "album"`, ordered by name |
| `count_ready_audios` | `folder_id: str` | `int` | Audios with `download_status = "ready"` |

---

### CategoryRepository

| Method | Parameters | Returns | Description |
|--------|------------|---------|-------------|
| `get_by_id` | `category_id: str` | `Optional[Category]` | Find by primary key |
| `get_all` | - | `List[Category]` | All categories ordered by name (casefold) |
| `find_by_name` | `name, exclude_id=None` | `Optional[Category]` | Case-insensitive lookup (Python `casefold()`) |
| `create` | `name, color` | `Category` | Create category |
| `delete` | `category_id: str` | `bool` | Delete category and its assignments |
| `existing_ids` | `category_ids` | `set[str]` | Which of the IDs exist |
| `media_counts` | - | `dict` | `{category_id: {"audio": n, "video": n}}` over existing media |
| `assignments` | - | `List[tuple]` | `(media_type, media_id, category_id)` of existing media |
| `get_media_category_ids` | `media_type, media_id` | `List[str]` | Categories of one media |
| `replace_media_categories` | `media_type, media_id, category_ids` | `None` | Replace the full category set of one media |
| `folder_counts` | - | `List[tuple]` | `(folder_id, category_id, count)` over media placed directly in each folder |

---

### StudyTrailRepository

| Method | Parameters | Returns | Description |
|--------|------------|---------|-------------|
| `get_by_id` | `trail_id: str` | `Optional[StudyTrail]` | Find by primary key |
| `get_all` | - | `List[StudyTrail]` | Ordered by `modified_date` desc |
| `create` | `name, description, color` | `StudyTrail` | Create trail |
| `delete` | `trail_id: str` | `bool` | Delete trail and its items |
| `get_items` | `trail_id: str` | `List[StudyTrailItem]` | Items ordered by `position` |
| `get_item` | `trail_id, item_id` | `Optional[StudyTrailItem]` | One item of a trail |
| `find_item` | `trail_id, media_type, media_id, mode` | `Optional[StudyTrailItem]` | Duplicate check |
| `add_item` | `trail_id, media_type, media_id, mode, note` | `StudyTrailItem` | Append at `max(position) + 1` |
| `delete_item` | `item: StudyTrailItem` | `None` | Delete and renumber positions `0..n-1` |
| `item_stats` | `trail_ids` | `dict` | `{trail_id: (item_count, completed_count)}` |
| `category_counts` | `trail_ids` | `List[tuple]` | `(trail_id, category_id, count)` over each trail's distinct existing media |
| `modes_for_media` | `media_type, media_id` | `dict` | `{trail_id: {mode, ...}}` for trails that contain the media |

### Module-level helpers

| Function | Description |
|----------|-------------|
| `delete_media_links(session, media_type, media_id)` | Remove a media's category assignments and trail items, renumber affected trails |
| `media_exists(session, media_type, media_id)` | `True` if the audio/video row exists (by primary key) |
| `load_media(session, refs)` | Bulk-load audios/videos by `(media_type, media_id)` (videos with their folder) |
| `renumber_trail_items(session, trail_id)` | Rewrite item positions as `0..n-1` keeping their order |

---

## Session Management

### Dependency Injection

For FastAPI endpoints:

```python
from app.db.database import get_db

@app.get("/audio/list")
async def list_audio(db: AsyncSession = Depends(get_db)):
    repo = AudioRepository(db)
    return await repo.get_all()
```

### Context Manager

For service layer:

```python
from app.db.database import get_db_context

async def process_audio():
    async with get_db_context() as session:
        repo = AudioRepository(session)
        # Operations auto-commit on success, rollback on error
```

---

## Initialization

### Database Creation

On application startup:

```python
# app/uwtv/main.py (simplified)
@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_security_config()                 # SECRET_KEY is required
    await init_db()
    await migrate_json_to_sqlite()
    await recompute_album_artists_from_tracks()
    ...
    yield

app = FastAPI(lifespan=lifespan)
```

`init_db()` runs two steps in one transaction:

1. `Base.metadata.create_all` creates any missing table. This is how new tables (`folders`, `categories`, `media_categories`, `study_trails`, `study_trail_items`) appear on an existing database. Existing tables are not altered by this step.
2. `_apply_schema_migrations()` adds columns that were introduced after a table already existed, using the idempotent helper `_add_column_if_missing()` (checks `PRAGMA table_info`, runs `ALTER TABLE ... ADD COLUMN`, and treats a concurrent "duplicate column name" error as success). It is safe to run on every startup.

Columns added by `_apply_schema_migrations()`:

| Table | Columns |
|-------|---------|
| `audios` | `source`, `external_id`, `storage_backend`, `s3_key`, `track_number`, `artist`, `play_count`, `last_played_at`, `transcription_error`, `transcription_provider`, `transcription_language`, `transcription_queued_at` |
| `videos` | `external_id`, `storage_backend`, `s3_key`, `track_number`, `play_count`, `last_played_at`, `transcription_error`, `transcription_provider`, `transcription_language`, `transcription_queued_at` |
| `folders` | `kind`, `source_url`, `external_playlist_id`, `cover_url`, `artist` |

It also creates the matching indexes (`CREATE INDEX IF NOT EXISTS`) and runs backfills: `external_id = youtube_id`, legacy playlist folders become `kind = "album"` (audio only) or `kind = "playlist"` (video only), and unnumbered videos in `kind = "playlist"` folders get a 1-based `track_number` in registration order.

`CHECK` constraints declared on the models (for example `storage_backend IN ('local', 's3')`) only exist on tables created from scratch, because SQLite cannot add them with `ALTER TABLE`.

### Migration from JSON

The system can migrate legacy JSON data:

```python
async def migrate_json_to_sqlite():
    """
    Migrates data from data/audios.json to SQLite.
    Only executes if database is empty.
    """
```

**Migration Process:**

1. Check if database has existing records
2. Load `data/audios.json` if exists
3. Create Audio records from JSON data
4. Parse datetime fields
5. Commit transaction

---

## SQL Schema

### audios Table

```sql
CREATE TABLE audios (
    id VARCHAR(100) PRIMARY KEY,
    title VARCHAR(500) NOT NULL,
    name VARCHAR(500) NOT NULL,
    youtube_id VARCHAR(100),
    url VARCHAR(1000),
    path VARCHAR(1000) NOT NULL DEFAULT '',
    directory VARCHAR(1000) NOT NULL DEFAULT '',
    format VARCHAR(20) NOT NULL DEFAULT 'm4a',
    filesize INTEGER NOT NULL DEFAULT 0,
    download_status VARCHAR(50) NOT NULL DEFAULT 'pending',
    download_progress INTEGER NOT NULL DEFAULT 0,
    download_error TEXT,
    transcription_status VARCHAR(50) NOT NULL DEFAULT 'none',
    transcription_path VARCHAR(1000) NOT NULL DEFAULT '',
    keywords TEXT NOT NULL DEFAULT '',
    created_date DATETIME NOT NULL,
    modified_date DATETIME NOT NULL,
    folder_id VARCHAR(100) REFERENCES folders (id),
    -- columns added by _apply_schema_migrations on older databases
    source VARCHAR(50) NOT NULL DEFAULT 'youtube',
    external_id VARCHAR(100),
    storage_backend VARCHAR(20) NOT NULL DEFAULT 'local',
    s3_key VARCHAR(1000),
    track_number INTEGER,
    artist VARCHAR(500),
    play_count INTEGER NOT NULL DEFAULT 0,
    last_played_at DATETIME,
    transcription_error TEXT,
    transcription_provider VARCHAR(50),
    transcription_language VARCHAR(50),
    transcription_queued_at DATETIME
);

CREATE INDEX ix_audios_youtube_id ON audios (youtube_id);
CREATE INDEX ix_audios_source ON audios (source);
CREATE INDEX ix_audios_external_id ON audios (external_id);
CREATE INDEX ix_audios_storage_backend ON audios (storage_backend);
CREATE INDEX ix_audios_folder_id ON audios (folder_id);
```

### videos Table

```sql
CREATE TABLE videos (
    id VARCHAR(100) PRIMARY KEY,
    title VARCHAR(500) NOT NULL,
    name VARCHAR(500) NOT NULL,
    youtube_id VARCHAR(100),
    url VARCHAR(1000),
    path VARCHAR(1000) NOT NULL DEFAULT '',
    directory VARCHAR(1000) NOT NULL DEFAULT '',
    format VARCHAR(20) NOT NULL DEFAULT 'mp4',
    filesize INTEGER NOT NULL DEFAULT 0,
    duration FLOAT,
    resolution VARCHAR(20) NOT NULL DEFAULT '',
    download_status VARCHAR(50) NOT NULL DEFAULT 'pending',
    download_progress INTEGER NOT NULL DEFAULT 0,
    download_error TEXT,
    transcription_status VARCHAR(50) NOT NULL DEFAULT 'none',
    transcription_path VARCHAR(1000),
    source VARCHAR(50) NOT NULL DEFAULT 'youtube',
    created_date DATETIME NOT NULL,
    modified_date DATETIME NOT NULL,
    folder_id VARCHAR(100) REFERENCES folders (id),
    -- columns added by _apply_schema_migrations on older databases
    external_id VARCHAR(100),
    storage_backend VARCHAR(20) NOT NULL DEFAULT 'local',
    s3_key VARCHAR(1000),
    track_number INTEGER,
    play_count INTEGER NOT NULL DEFAULT 0,
    last_played_at DATETIME,
    transcription_error TEXT,
    transcription_provider VARCHAR(50),
    transcription_language VARCHAR(50),
    transcription_queued_at DATETIME
);

CREATE INDEX ix_videos_youtube_id ON videos (youtube_id);
CREATE INDEX ix_videos_source ON videos (source);
CREATE INDEX ix_videos_external_id ON videos (external_id);
CREATE INDEX ix_videos_storage_backend ON videos (storage_backend);
CREATE INDEX ix_videos_folder_id ON videos (folder_id);
```

### folders Table

```sql
CREATE TABLE folders (
    id VARCHAR(100) NOT NULL PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    parent_id VARCHAR(100) REFERENCES folders (id),
    description TEXT,
    color VARCHAR(20),
    icon VARCHAR(50),
    kind VARCHAR(20) NOT NULL,              -- 'folder' | 'album' | 'playlist'
    source_url VARCHAR(1000),
    external_playlist_id VARCHAR(100),
    cover_url VARCHAR(1000),
    artist VARCHAR(500),
    created_date DATETIME NOT NULL,
    modified_date DATETIME NOT NULL
);

CREATE INDEX ix_folders_parent_id ON folders (parent_id);
CREATE INDEX ix_folders_kind ON folders (kind);
CREATE INDEX ix_folders_external_playlist_id ON folders (external_playlist_id);
```

### categories and media_categories Tables

```sql
CREATE TABLE categories (
    id VARCHAR(100) NOT NULL PRIMARY KEY,
    name VARCHAR(60) NOT NULL,
    color VARCHAR(20),
    created_date DATETIME NOT NULL
);

CREATE UNIQUE INDEX uq_categories_name_lower ON categories (lower(name));

CREATE TABLE media_categories (
    category_id VARCHAR(100) NOT NULL REFERENCES categories (id),
    media_type VARCHAR(10) NOT NULL,
    media_id VARCHAR(100) NOT NULL,
    created_date DATETIME NOT NULL,
    PRIMARY KEY (category_id, media_type, media_id),
    CONSTRAINT ck_media_categories_media_type CHECK (media_type IN ('audio', 'video'))
);

CREATE INDEX ix_media_categories_category_id ON media_categories (category_id);
CREATE INDEX ix_media_categories_media ON media_categories (media_type, media_id);
```

### study_trails and study_trail_items Tables

```sql
CREATE TABLE study_trails (
    id VARCHAR(100) NOT NULL PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    description TEXT,
    color VARCHAR(20),
    created_date DATETIME NOT NULL,
    modified_date DATETIME NOT NULL
);

CREATE TABLE study_trail_items (
    id VARCHAR(100) NOT NULL PRIMARY KEY,
    trail_id VARCHAR(100) NOT NULL REFERENCES study_trails (id),
    media_type VARCHAR(10) NOT NULL,
    media_id VARCHAR(100) NOT NULL,
    mode VARCHAR(20) NOT NULL,
    position INTEGER NOT NULL,
    note TEXT,
    completed_at DATETIME,
    created_date DATETIME NOT NULL,
    CONSTRAINT ck_study_trail_items_media_type CHECK (media_type IN ('audio', 'video')),
    CONSTRAINT ck_study_trail_items_mode CHECK (mode IN ('media', 'transcription')),
    CONSTRAINT uq_study_trail_items_media_mode UNIQUE (trail_id, media_type, media_id, mode)
);

CREATE INDEX ix_study_trail_items_trail_id ON study_trail_items (trail_id);
CREATE INDEX ix_study_trail_items_media ON study_trail_items (media_type, media_id);
```

The `REFERENCES` clauses are declared but not enforced (no `PRAGMA foreign_keys`); see [Media references and foreign keys](#media-references-and-foreign-keys).

---

## Query Examples

### List Ready Audios with Transcription

```python
from sqlalchemy import select

async with get_db_context() as session:
    result = await session.execute(
        select(Audio)
        .where(Audio.download_status == "ready")
        .where(Audio.transcription_status == "ended")
        .order_by(Audio.modified_date.desc())
    )
    audios = result.scalars().all()
```

### Search Audios by Title

```python
async with get_db_context() as session:
    result = await session.execute(
        select(Audio)
        .where(Audio.title.ilike(f"%{search_term}%"))
    )
    audios = result.scalars().all()
```

### Get Download Statistics

```python
from sqlalchemy import func

async with get_db_context() as session:
    result = await session.execute(
        select(
            Audio.download_status,
            func.count(Audio.id)
        ).group_by(Audio.download_status)
    )
    stats = {status: count for status, count in result}
```
