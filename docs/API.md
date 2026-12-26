# API Reference

Complete API documentation for YouTube Downloader.

## Base URL

```
http://localhost:8000
```

## Authentication

All endpoints (except `/auth/token` and the web client served at `/` and `/static`) require JWT authentication. Tokens are signed with `SECRET_KEY` (HS256) and expire after 30 minutes.

### Headers

```
Authorization: Bearer <token>
```

### Media streams and SSE (`?token=`)

Browser `<audio>`/`<video>` elements and `EventSource` cannot send an `Authorization` header, so these endpoints also accept the token as a `token` query parameter:

| Endpoint | Header | `?token=` | Missing token | Invalid / expired token |
|----------|--------|-----------|---------------|-------------------------|
| `GET /audio/stream/{audio_id}` | Yes (takes precedence) | Yes | 401 | 403 |
| `GET /video/stream/{video_id}` | Yes (takes precedence) | Yes | 401 | 403 |
| `GET /audio/download-events` | Yes (takes precedence) | Yes | 403 | 403 |

```html
<video src="/video/stream/VIDEO_ID?token=eyJhbGciOiJIUzI1NiIs..." controls></video>
```

Every other endpoint (including the legacy `GET /video/{video_id}` and `GET /audios/{audio_id}/stream/`) accepts the header only and returns `401` when it is missing, invalid or expired.

---

## Endpoints

### Authentication

#### POST /auth/token

Get JWT access token. Accepted clients come from `AUTHORIZED_CLIENTS` (see README); when that variable is absent, the built-in web client pair `your_client_id` / `your_client_secret` is accepted.

**Request Body:**
```json
{
  "client_id": "your_client_id",
  "client_secret": "your_client_secret"
}
```

**Response:**
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer"
}
```

**Errors:** `401` invalid credentials.

---

### Audio

#### GET /audio/list

List all audio records (ordered by `modified_date` descending).

**Response:**
```json
{
  "audio_files": [
    {
      "id": "dQw4w9WgXcQ",
      "title": "Song Title",
      "name": "Song Title",
      "youtube_id": "dQw4w9WgXcQ",
      "source": "youtube",
      "external_id": "dQw4w9WgXcQ",
      "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
      "path": "audio/dQw4w9WgXcQ/Song Title.m4a",
      "directory": "audio/dQw4w9WgXcQ",
      "format": "m4a",
      "filesize": 15000000,
      "storage_backend": "local",
      "s3_key": null,
      "download_status": "ready",
      "download_progress": 100,
      "download_error": null,
      "transcription_status": "ended",
      "transcription_path": "audio/dQw4w9WgXcQ/Song Title.md",
      "transcription_error": null,
      "folder_id": null,
      "track_number": null,
      "artist": null,
      "keywords": [],
      "play_count": 3,
      "last_played_at": "2024-01-16T20:12:00",
      "created_date": "2024-01-15T10:30:00",
      "modified_date": "2024-01-15T10:35:00"
    }
  ]
}
```

`transcription_error` is a short reason (up to 300 characters) of the last failed transcription. It is `null` unless `transcription_status` is `error`, and may be `null` for failures recorded before this field existed.

#### POST /audio/download

Register an audio and add it to the download queue. Playlist URLs are rejected — use `POST /audio/playlist`.

**Request Body:**
```json
{
  "url": "https://www.youtube.com/watch?v=VIDEO_ID",
  "high_quality": true,
  "folder_id": null
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `url` | string (URL) | Yes | Media URL |
| `high_quality` | boolean | No | Default `true` |
| `folder_id` | string | No | ID of an existing album (`kind = "album"`); the track is appended with the next `track_number` |

**Response:**
```json
{
  "status": "processando",
  "message": "O áudio foi registrado e adicionado à fila de downloads",
  "audio_id": "VIDEO_ID",
  "task_id": "1b6f0c2e-6a4d-4c1e-9d0b-2f3e7a9c8d11",
  "url": "https://www.youtube.com/watch?v=VIDEO_ID"
}
```

**Errors:** `400` playlist URL, or `folder_id` is not an album; `404` `folder_id` not found.

#### POST /audio/playlist

Download every entry of a playlist as audio into a folder with `kind = "album"`, assigning `track_number` in playlist order. Each new track is added to the download queue; with `skip_existing` (default `true`), entries already downloaded or in progress are skipped.

**Re-import:** sending the same playlist again reuses its album instead of creating a new one. The album is the one already linked to the playlist id (`external_playlist_id`); failing that, an album not linked to any playlist that holds most of this playlist's already-downloaded tracks and whose tracks are mostly from this playlist (e.g. an album made by hand). A reused album gets the playlist id, source URL, cover and artist filled in where empty. A new album is created only when neither exists. Already-filed tracks are never moved to another folder.

**Request Body:**
```json
{
  "url": "https://www.youtube.com/playlist?list=PLAYLIST_ID",
  "high_quality": false,
  "skip_existing": true
}
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `url` | string (URL) | - | Playlist URL |
| `high_quality` | boolean | `false` | Audio quality |
| `skip_existing` | boolean | `true` | Do not re-download entries that already exist (they are still numbered and, if they have no folder, attached to the album) |

**Response:**
```json
{
  "playlist_title": "Album Title",
  "playlist_url": "https://www.youtube.com/playlist?list=PLAYLIST_ID",
  "folder_id": "6f1d2c3b-8a7e-4f60-9b1a-0c2d3e4f5a6b",
  "total_items": 12,
  "queued_items": 11,
  "skipped_items": 1,
  "failed_items": 0,
  "tasks": [
    {
      "item_id": "VIDEO_ID",
      "youtube_id": "VIDEO_ID",
      "item_type": "audio",
      "task_id": "1b6f0c2e-6a4d-4c1e-9d0b-2f3e7a9c8d11",
      "title": "Track 1",
      "url": "https://www.youtube.com/watch?v=VIDEO_ID",
      "skipped": false
    }
  ]
}
```

**Errors:** `400` invalid playlist, or more entries than `MAX_PLAYLIST_ENTRIES` (default 500).

#### GET /audio/download-status/{audio_id}

Get download progress. The database is the source of truth; live SSE progress is used while the download is still running.

**Response:**
```json
{
  "audio_id": "VIDEO_ID",
  "download_status": "downloading",
  "download_progress": 45,
  "download_error": "",
  "live_updates": true
}
```

**Errors:** `404` audio not found.

#### GET /audio/stream/{audio_id}

Stream an audio file. Requires a token (header or `?token=`, see [Authentication](#media-streams-and-sse-token)). Local files are served with HTTP Range support (`206 Partial Content`); S3-backed rows return a `302` redirect to a presigned URL.

**Query Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| `token` | string | JWT token (alternative to header) |

**Response:** Audio file with `Content-Type` `audio/mp4` (`.m4a`), `audio/mpeg` (`.mp3`) or `audio/wav` (`.wav`)

**Errors:** `401` token missing; `403` token invalid; `404` audio or file not found.

#### GET /audios/{audio_id}/stream/

Legacy audio stream (header auth only, no Range support). Prefer `GET /audio/stream/{audio_id}`.

#### GET /audio/check_exists

Check if audio already exists.

**Query Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| `youtube_url` | string | Media URL |

**Response:**
```json
{
  "exists": true,
  "message": "Este áudio já foi baixado com sucesso",
  "audio_info": { ... }
}
```

`exists` is `false` (with an explanatory `message`) when the URL is not recognized, the audio is not registered, the download is not complete, or the file is missing/empty.

#### DELETE /audio/{audio_id}

Delete audio file and metadata. Also removes the audio's category assignments and study-trail items.

**Response:**
```json
{
  "status": "success",
  "message": "Áudio VIDEO_ID excluído com sucesso"
}
```

**Errors:** `404` audio not found.

#### PUT /audio/{audio_id}/folder

Move an audio to a folder. See [Folders](#folders).

#### POST /audio/{audio_id}/played

Register one playback. See [Play Statistics](#play-statistics).

---

### Video

#### GET /videos

List video files found by scanning the video directory on disk (`.mp4`, `.webm`; `id` is the first 8 hex chars of an MD5 of the file path), plus entries of the legacy videos JSON file. S3-only rows are not listed; use `/video/list-downloads`.

**Query Parameters:**
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `sort_by` | string | `none` | `title`, `date` or `none` |

**Response:**
```json
{
  "videos": [
    {
      "id": "3f2a9c1e",
      "name": "Video Name",
      "path": "VIDEO_ID/Video Name.mp4",
      "type": "mp4",
      "created_date": "2024-01-15T10:30:00",
      "modified_date": "2024-01-15T10:45:00",
      "size": 500000000,
      "source": "local",
      "url": null
    }
  ]
}
```

#### GET /video/list-downloads

List downloaded videos (database records).

**Response:**
```json
{
  "videos": [
    {
      "id": "VIDEO_ID",
      "title": "Episode 1",
      "name": "Episode 1",
      "youtube_id": "VIDEO_ID",
      "external_id": "VIDEO_ID",
      "url": "https://www.youtube.com/watch?v=VIDEO_ID",
      "path": "videos/VIDEO_ID/Episode 1.mp4",
      "directory": "videos/VIDEO_ID",
      "format": "mp4",
      "filesize": 500000000,
      "duration": 600.0,
      "resolution": "1080p",
      "storage_backend": "local",
      "s3_key": null,
      "download_status": "ready",
      "download_progress": 100,
      "download_error": null,
      "transcription_status": "none",
      "transcription_path": null,
      "transcription_error": null,
      "folder_id": "6f1d2c3b-8a7e-4f60-9b1a-0c2d3e4f5a6b",
      "track_number": 1,
      "folder_name": "Machine Learning Course",
      "folder_kind": "playlist",
      "folder_cover_url": "https://i.ytimg.com/vi/VIDEO_ID/hqdefault.jpg",
      "source": "youtube",
      "play_count": 0,
      "last_played_at": null,
      "created_date": "2024-01-15T10:30:00",
      "modified_date": "2024-01-15T10:45:00"
    }
  ]
}
```

`folder_name`, `folder_kind` and `folder_cover_url` describe the video's folder (`null` when the video is at the root). `folder_kind: "playlist"` marks an episode of a collection. `transcription_error` works as in `GET /audio/list`.

#### POST /video/download

Start video download from YouTube. Playlist URLs are rejected — use `POST /video/playlist`.

**Request Body:**
```json
{
  "url": "https://www.youtube.com/watch?v=VIDEO_ID",
  "resolution": "1080p"
}
```

**Resolution Options:** `360p`, `480p`, `720p`, `1080p`, `1440p`, `2160p`, `best`

**Response:**
```json
{
  "status": "processando",
  "message": "O vídeo foi registrado e o download foi iniciado",
  "video_id": "VIDEO_ID",
  "resolution": "1080p",
  "url": "https://www.youtube.com/watch?v=VIDEO_ID"
}
```

#### POST /video/playlist

Download every entry of a playlist as video into a folder with `kind = "playlist"` (a "collection") and assigns `track_number` (episode order). Re-importing the same playlist reuses its collection, by the same rules as the audio album above. Videos are downloaded one after another in a background task (not through the audio download queue), so `task_id` is always `null`.

**Request Body:**
```json
{
  "url": "https://www.youtube.com/playlist?list=PLAYLIST_ID",
  "resolution": "1080p",
  "skip_existing": true
}
```

**Response:** Same shape as [`POST /audio/playlist`](#post-audioplaylist), with `item_type: "video"`.

**Errors:** `400` invalid playlist, or more entries than `MAX_PLAYLIST_ENTRIES` (default 500).

#### GET /video/download-status/{video_id}

Get video download progress.

**Response:**
```json
{
  "video_id": "VIDEO_ID",
  "download_status": "downloading",
  "download_progress": 60,
  "download_error": "",
  "resolution": "1080p",
  "duration": 600.0,
  "filesize": 0
}
```

**Errors:** `404` video not found.

#### GET /video/stream/{video_id}

Stream a downloaded video. `video_id` may be the YouTube ID or the row ID. Requires a token (header or `?token=`, see [Authentication](#media-streams-and-sse-token)).

Local files are served inline with HTTP Range support: the response carries `Accept-Ranges: bytes`, a `Range` request returns `206 Partial Content` with `Content-Range`, and an unsatisfiable range returns `416`. This lets the browser seek natively. S3-backed rows return a `302` redirect to a presigned URL.

**Query Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| `token` | string | JWT token (alternative to header) |

**Response:** Video file with `Content-Type` `video/mp4`, `video/webm` or `video/x-matroska`

**Errors:** `400` video not ready (`download_status` is not `ready`); `401` token missing; `403` token invalid; `404` video or file not found.

#### GET /video/{video_id}

Legacy video stream (header auth only, no Range support). Prefer `GET /video/stream/{video_id}`.

#### DELETE /video/{video_id}

Delete video file and metadata. Also removes the video's category assignments and study-trail items.

**Response:**
```json
{
  "status": "success",
  "message": "Vídeo VIDEO_ID excluído com sucesso"
}
```

**Errors:** `404` video not found.

#### PUT /video/{video_id}/folder

Move a video to a folder. See [Folders](#folders).

#### POST /video/{video_id}/played

Register one playback. See [Play Statistics](#play-statistics).

---

### Transcription

#### POST /audio/transcribe

Queue a transcription for an audio or video. Transcriptions run in a dedicated executor limited by `TRANSCRIPTION_CONCURRENCY` (default 2).

**Request Body:**
```json
{
  "file_id": "AUDIO_ID",
  "provider": "groq",
  "language": "pt",
  "media_type": "audio",
  "overwrite": false
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `file_id` | string | Yes | Audio or video ID |
| `provider` | string | No | Default `groq` |
| `language` | string | No | Default `pt` |
| `media_type` | string | No | `audio` or `video`: look only at that type (an audio and a video can share the same ID). Omitted: audio, then video, then a search on disk |
| `overwrite` | boolean | No | Default `false`. `true` transcribes again an item that already has a transcription |

**Providers:** `groq` (default), `openai`, `fast`, `local`. Only `groq` works out of the box: the packages of the others are not installed, so those transcriptions end in `error`. The web client offers only `groq`.

**Language:** language code string, default `pt`.

**Response:**
```json
{
  "file_id": "AUDIO_ID",
  "transcription_path": "/path/to/youtube_downloader/downloads/audio/AUDIO_ID/file.md",
  "segments": null,
  "status": "processing",
  "message": "A transcrição foi enfileirada"
}
```

If a transcription is already queued or running, `status` is `processing` with `message` `"A transcrição já está em andamento"`. If it already exists, `status` is `success` with `message` `"Transcrição já existe"`.

**Server restart:** items still `queued` go back to the queue in the order they were submitted, with the `provider` and `language` of each submission. An item that was `started` becomes `error`.

**Overwrite:** the current `.md` is replaced only when the new transcription succeeds, and stays readable meanwhile through `GET /audio/transcription/{file_id}`. If the new one fails, is incomplete or empty, is cancelled, or the server restarts, the item goes back to `ended` with the previous file. `overwrite` does not restart an item that is already `queued` or `started`.

**Errors:** `404` audio/video not found.

#### POST /audio/transcribe/batch

Queue the transcription of 1 to 2000 audios/videos. Never overwrites an existing transcription.

**Request Body:**
```json
{
  "items": [
    {"file_id": "AUDIO_ID", "media_type": "audio"},
    {"file_id": "VIDEO_ID", "media_type": "video"}
  ],
  "provider": "groq",
  "language": "pt"
}
```

**Response:**
```json
{
  "submitted": [{"file_id": "AUDIO_ID", "media_type": "audio"}],
  "skipped": [],
  "failed": [
    {"file_id": "VIDEO_ID", "media_type": "video", "detail": "Arquivo de áudio/vídeo não encontrado: VIDEO_ID"}
  ]
}
```

`skipped` lists items already transcribed or already in the queue. The failure of one item does not affect the others. Media stored in S3 is downloaded only when the item leaves the queue, so a missing object shows up later as `transcription_status: "error"`.

**Errors:** `422` empty list, more than 2000 items or invalid `media_type`.

#### POST /transcription/download

Download finished transcriptions as a ZIP file.

**Request Body** (1 to 2000 items):
```json
{
  "items": [{"file_id": "AUDIO_ID", "media_type": "audio"}]
}
```

**Response:** `application/zip` named `transcricoes.zip`, with one `<slug>.md` per item. The slug comes from the media `name` (`Áudio: Exemplo.m4a` becomes `audio-exemplo.md`), or `transcription_<id>` when it is empty. Repeated names get `-2`, `-3`, and so on. Items without a finished transcription are ignored.

**Errors:** `404` none of the items has a transcription; `422` empty list, more than 2000 items or invalid `media_type`.

#### POST /transcription/queue/cancel

Cancel every transcription waiting in the queue (`queued`). The one already running (`started`) continues. A cancelled re-transcription goes back to `ended` with its previous text; the others go back to `none`.

**Response:**
```json
{"cancelled": 12}
```

#### GET /audio/transcription/{file_id}

Get transcription file content (audio or video).

**Query Parameters:**
- `media_type` (optional): `audio` or `video`. An audio and a video can share the same ID; without this parameter the audio is tried first.

**Response:** Markdown file with `Content-Type: text/markdown`

**Errors:** `404` transcription not found.

#### GET /audio/transcription_status/{file_id}

Get transcription status of an audio or video.

**Response:**
```json
{
  "file_id": "AUDIO_ID",
  "status": "ended",
  "transcription_path": "audio/AUDIO_ID/file.md",
  "media_type": "audio"
}
```

**Status Values:** `none`, `queued`, `started`, `ended`, `error`

`transcription_path` is `null` unless `status` is `ended`.

#### DELETE /audio/transcription/{file_id}

Delete (or cancel, when `queued`/`started`) the transcription of an audio or video. Resets the status to `none`, except when cancelling an overwrite: the item goes back to `ended` with the previous file. Study-trail items that point at the transcription are kept (they become unavailable).

If the transcription finishes just before the cancellation, the result is kept and `message` says so.

**Query Parameters:**
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `media_type` | string | - | `audio` or `video`. Omitted: audio, then video |

**Response:**
```json
{
  "status": "success",
  "message": "Transcrição excluída com sucesso",
  "file_id": "AUDIO_ID",
  "previous_status": "ended"
}
```

**Errors:** `404` audio/video not found or no transcription.

#### GET /transcription/search

Full-text search inside finished transcription files (`.md`) of audios and videos. Case-insensitive. Files larger than 5 MB are skipped. Results are sorted by `match_count` (descending) and capped at 100.

**Query Parameters:**
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `q` | string | - | Search term (2–200 chars) |
| `kind` | string | `all` | `all`, `audio` or `video` |

**Response:**
```json
{
  "query": "machine learning",
  "kind": "all",
  "scanned": 42,
  "truncated": false,
  "total_matches": 1,
  "results": [
    {
      "file_id": "AUDIO_ID",
      "media_type": "audio",
      "title": "Lecture 3",
      "snippet": "…introduction to <mark>machine learning</mark> models…",
      "match_count": 4
    }
  ]
}
```

The `snippet` is HTML-escaped around a `<mark>` element. `truncated` is `true` when `total_matches` exceeds 100.

---

### Folders

Folders organize audios and videos in a tree. A folder's `kind` is `folder` (user folder), `album` (audio playlist, created by `POST /audio/playlist`) or `playlist` (video collection, created by `POST /video/playlist`).

**Folder object** (`FolderResponse`):
```json
{
  "id": "6f1d2c3b-8a7e-4f60-9b1a-0c2d3e4f5a6b",
  "name": "Machine Learning Course",
  "parent_id": null,
  "description": "Playlist",
  "color": "#FF5733",
  "icon": "playlist",
  "kind": "playlist",
  "source_url": "https://www.youtube.com/playlist?list=PLAYLIST_ID",
  "external_playlist_id": "PLAYLIST_ID",
  "cover_url": "https://i.ytimg.com/vi/VIDEO_ID/hqdefault.jpg",
  "artist": null,
  "created_date": "2024-01-15T10:30:00",
  "modified_date": "2024-01-15T10:30:00"
}
```

#### POST /folders

Create a folder.

**Request Body:**
```json
{
  "name": "Study",
  "parent_id": null,
  "description": "Courses and lectures",
  "color": "#FF5733",
  "icon": "folder",
  "kind": "folder"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `name` | string | Yes | 1–255 chars |
| `parent_id` | string | No | Parent folder ID (`null` for root) |
| `description` | string | No | Free text |
| `color` | string | No | Hex color `#RRGGBB` |
| `icon` | string | No | Max 50 chars |
| `kind` | string | No | `folder` (default) or `playlist` — a video collection, which starts empty. Albums (`album`) are only created by importing a playlist; `kind: "album"` returns `422` |

**Response:** Folder object.

**Errors:** `404` parent not found; `422` validation error.

#### GET /folders

List folders.

**Query Parameters:**
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `tree` | boolean | `true` | `true`: root folders with nested `children` and `item_count`; `false`: flat list of all folders |

**Response:** Array of folder objects with `children` and `item_count`. With `tree=false`, every entry has `children: []` and `item_count: 0`.

#### GET /folders/root

List root folders (no parent). **Response:** Array of folder objects.

#### GET /folders/{folder_id}

Get a folder.

**Query Parameters:**
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `include_items` | boolean | `true` | Include the folder's audios and videos |

**Response:** Folder object plus `audios`, `videos` (record dicts ordered by `track_number`, then `created_date`) and `item_count`.

**Errors:** `404` folder not found.

#### GET /folders/{folder_id}/children

List direct subfolders. **Response:** Array of folder objects. **Errors:** `404` folder not found.

#### GET /folders/{folder_id}/items

List the folder's audios and videos.

**Response:**
```json
{
  "audios": [ ... ],
  "videos": [ ... ],
  "item_count": 2
}
```

**Errors:** `404` folder not found.

#### GET /folders/{folder_id}/path

Breadcrumb from the root to the folder.

**Response:**
```json
{
  "path": [ { "id": "...", "name": "Study", ... }, { "id": "...", "name": "ML", ... } ],
  "full_path": "Study / ML"
}
```

**Errors:** `404` folder not found.

#### PUT /folders/{folder_id}

Update a folder (partial). Send `parent_id: ""` to move it to the root.

**Request Body:** Same fields as `POST /folders`, all optional.

**Response:** Folder object.

**Errors:** `400` folder set as its own parent, or moved into a descendant; `404` folder or parent not found.

#### DELETE /folders/{folder_id}

Delete a folder.

**Query Parameters:**
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `force` | boolean | `false` | Delete even if it has items; items are moved to the parent folder (or root) |

**Response:**
```json
{
  "message": "Pasta excluída com sucesso",
  "folder_id": "6f1d2c3b-8a7e-4f60-9b1a-0c2d3e4f5a6b"
}
```

**Errors:** `400` folder has subfolders, or has items and `force` is `false`; `404` folder not found.

#### PUT /audio/{audio_id}/folder

#### PUT /video/{video_id}/folder

Move one audio/video to a folder (`folder_id: null` moves it to the root).

**Request Body:**
```json
{
  "folder_id": "6f1d2c3b-8a7e-4f60-9b1a-0c2d3e4f5a6b"
}
```

**Response:**
```json
{
  "message": "Áudio movido com sucesso",
  "audio_id": "VIDEO_ID",
  "folder_id": "6f1d2c3b-8a7e-4f60-9b1a-0c2d3e4f5a6b"
}
```

The video variant returns `video_id` and `"Vídeo movido com sucesso"`.

**Collection episode order (videos only):** a collection (`kind = "playlist"`) keeps its episodes numbered `1..n` in `track_number`. A video that enters a collection becomes its last episode. A video that leaves one gets `track_number = null`, and the remaining episodes are renumbered without gaps. Moving a video to the folder it is already in changes nothing. `DELETE /folders/{id}?force=true` on a collection moves its videos out with `track_number = null`.

**Errors:** `404` media or folder not found.

#### GET /folders/root/items

Items that are not in any folder.

**Response:**
```json
{
  "audios": [],
  "videos": [],
  "item_count": 0
}
```

#### PUT /folders/bulk-move

Move several audios and videos to one folder (`folder_id: null` moves them to the root). Videos follow the collection episode order rules above. IDs that do not exist are skipped.

**Request Body:**
```json
{
  "audio_ids": ["..."],
  "video_ids": ["..."],
  "folder_id": "6f1d2c3b-8a7e-4f60-9b1a-0c2d3e4f5a6b"
}
```

**Response:**
```json
{
  "message": "Itens movidos com sucesso",
  "moved_audios": 0,
  "moved_videos": 2,
  "folder_id": "6f1d2c3b-8a7e-4f60-9b1a-0c2d3e4f5a6b"
}
```

**Errors:** `404` target folder not found.

---

### Albums

Albums are folders with `kind = "album"` (audio playlists).

#### GET /albums

List albums ordered by name.

**Response:** Array of folder objects with `track_count` (audios in the album) and `ready_count` (audios with `download_status = "ready"`).

#### GET /albums/{folder_id}

Album detail with `tracks` (audio records ordered by `track_number`, then `created_date`), plus `track_count` and `ready_count`.

**Errors:** `404` folder not found or not an album.

#### POST /albums/{folder_id}/refresh-artists

Fetch missing `artist` values for ready tracks via yt-dlp, then recompute the album `artist` from the majority of track artists.

**Response:**
```json
{
  "updated": 8,
  "skipped": 3,
  "failed": 1,
  "folder_artist": "Artist Name"
}
```

**Errors:** `404` folder not found or not an album.

---

### Play Statistics

#### POST /audio/{audio_id}/played

#### POST /video/{video_id}/played

Increment `play_count` and set `last_played_at`. Does not change `modified_date`. The video variant accepts the row `id` or the `youtube_id`.

**Response:**
```json
{
  "id": "VIDEO_ID",
  "play_count": 4,
  "last_played_at": "2024-01-16T20:12:00"
}
```

**Errors:** `404` media not found.

#### GET /stats/most-played

Most played audios (album tracks included) and videos, with `play_count > 0`, ordered by `play_count` then `last_played_at` (descending).

**Query Parameters:**
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `limit` | int | `20` | 1–100, applied to each list |

**Response:**
```json
{
  "audios": [ ... ],
  "videos": [ ... ]
}
```

---

### Categories

Categories are user-defined tags applied to audios and videos (many-to-many). Assignments are keyed by `(media_type, media_id)`, where `media_type` is `audio` or `video` and `media_id` is the media's database primary key (`id`).

**Category object:**
```json
{
  "id": "2b9c1f4e-3d5a-4e6b-8c7d-9e0f1a2b3c4d",
  "name": "Machine Learning",
  "color": "#6C8EF5",
  "created_date": "2024-01-15T10:30:00",
  "audio_count": 12,
  "video_count": 3
}
```

`audio_count` and `video_count` only count media that still exist.

#### GET /categories

List categories ordered by name (case-insensitive). **Response:** Array of category objects.

#### POST /categories

Create a category. Returns `201 Created`.

**Request Body:**
```json
{
  "name": "Machine Learning",
  "color": "#6C8EF5"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `name` | string | Yes | 1–60 chars after trimming whitespace; unique (case-insensitive) |
| `color` | string | No | Hex color `#RRGGBB` |

**Response:** Category object.

**Errors:** `409` a category with the same name already exists (compared trimmed and case-insensitively, including non-ASCII letters, e.g. `Ética` = `ÉTICA`); `422` validation error.

#### PUT /categories/{category_id}

Partial update. Omitted fields are kept; `color: null` clears the color.

**Request Body:**
```json
{
  "name": "ML",
  "color": null
}
```

**Response:** Category object.

**Errors:** `404` category not found; `409` duplicate name; `422` `name: null` or validation error.

#### DELETE /categories/{category_id}

Delete a category and all its assignments.

**Response:**
```json
{
  "message": "Categoria excluída com sucesso",
  "id": "2b9c1f4e-3d5a-4e6b-8c7d-9e0f1a2b3c4d"
}
```

**Errors:** `404` category not found.

#### GET /categories/assignments

Category IDs of every media that still exists, grouped by media type.

**Response:**
```json
{
  "audio": {
    "dQw4w9WgXcQ": ["2b9c1f4e-3d5a-4e6b-8c7d-9e0f1a2b3c4d"]
  },
  "video": {}
}
```

#### PUT /categories/assign/{media_type}/{media_id}

**Replace** the full set of categories of one media. Duplicate IDs are ignored; an empty list removes all categories.

**Path Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| `media_type` | string | `audio` or `video` |
| `media_id` | string | Media primary key (`id`) |

**Request Body:**
```json
{
  "category_ids": ["2b9c1f4e-3d5a-4e6b-8c7d-9e0f1a2b3c4d"]
}
```

**Response:**
```json
{
  "media_type": "audio",
  "media_id": "dQw4w9WgXcQ",
  "category_ids": ["2b9c1f4e-3d5a-4e6b-8c7d-9e0f1a2b3c4d"]
}
```

**Errors:** `400` invalid `media_type` or unknown category IDs; `404` media not found.

#### GET /categories/by-folder

Category summary per folder (including albums and collections), counting media placed directly in each folder. Folders without categorized media are omitted. Entries are sorted by `count` (descending), then name.

**Response:**
```json
{
  "6f1d2c3b-8a7e-4f60-9b1a-0c2d3e4f5a6b": [
    { "id": "2b9c1f4e-3d5a-4e6b-8c7d-9e0f1a2b3c4d", "name": "Machine Learning", "color": "#6C8EF5", "count": 5 }
  ]
}
```

---

### Study Trails

A study trail ("trilha") is an ordered list of items. Each item points at a media (`media_type` + `media_id`, the database primary key) in one of two modes: `media` (play the audio/video) or `transcription` (read its transcription). The same media can appear once per mode in a trail.

**Trail object** (list entries):
```json
{
  "id": "7a8b9c0d-1e2f-4a3b-8c5d-6e7f8a9b0c1d",
  "name": "Intro to ML",
  "description": "Watch in order, then review the transcriptions",
  "color": "#FF5733",
  "created_date": "2024-01-15T10:30:00",
  "modified_date": "2024-01-16T09:00:00",
  "item_count": 4,
  "completed_count": 1,
  "categories": [
    { "id": "2b9c1f4e-3d5a-4e6b-8c7d-9e0f1a2b3c4d", "name": "Machine Learning", "color": "#6C8EF5", "count": 3 }
  ],
  "contains": []
}
```

- `categories`: category summary over the trail's distinct existing media.
- `contains`: only filled when `GET /trails` is called with `media_type` and `media_id`; lists the modes (`media`, `transcription`) in which that media is already in the trail.

**Trail detail** (returned by `GET /trails/{trail_id}`, `POST /trails`, `PUT /trails/{trail_id}` and `PUT /trails/{trail_id}/order`) is the trail object plus `items`, ordered by `position`.

**Item object:**
```json
{
  "id": "c3d4e5f6-a7b8-4c9d-8e0f-1a2b3c4d5e6f",
  "trail_id": "7a8b9c0d-1e2f-4a3b-8c5d-6e7f8a9b0c1d",
  "media_type": "video",
  "media_id": "VIDEO_ID",
  "mode": "media",
  "position": 0,
  "note": "Pay attention to the gradient descent part",
  "completed": false,
  "completed_at": null,
  "created_date": "2024-01-15T10:31:00",
  "media": { "id": "VIDEO_ID", "title": "Episode 1", ... },
  "available": true
}
```

- `position`: 0-based.
- `media`: the audio/video record, or `null` if the media no longer exists.
- `available`: `false` when the media does not exist, or when `mode` is `transcription` and the media's `transcription_status` is not `ended`.

#### GET /trails

List trails ordered by `modified_date` (descending).

**Query Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| `media_type` | string | Optional, `audio` or `video`; must be sent together with `media_id` |
| `media_id` | string | Optional media primary key; fills `contains` |

**Response:** Array of trail objects.

**Errors:** `400` only one of `media_type`/`media_id` sent, or invalid `media_type`.

#### POST /trails

Create an empty trail. Returns `201 Created`.

**Request Body:**
```json
{
  "name": "Intro to ML",
  "description": "Watch in order",
  "color": "#FF5733"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `name` | string | Yes | 1–120 chars after trimming whitespace |
| `description` | string | No | Max 2000 chars |
| `color` | string | No | Hex color `#RRGGBB` |

**Response:** Trail detail.

**Errors:** `422` validation error.

#### GET /trails/{trail_id}

**Response:** Trail detail. **Errors:** `404` trail not found.

#### PUT /trails/{trail_id}

Partial update. Omitted fields are kept; explicit `null` clears `description` or `color` (`name` cannot be cleared).

**Response:** Trail detail.

**Errors:** `404` trail not found; `422` `name: null` or validation error.

#### DELETE /trails/{trail_id}

Delete a trail and all its items.

**Response:**
```json
{
  "message": "Trilha excluída com sucesso",
  "id": "7a8b9c0d-1e2f-4a3b-8c5d-6e7f8a9b0c1d"
}
```

**Errors:** `404` trail not found.

#### POST /trails/{trail_id}/items

Append an item at the end of the trail. Returns `201 Created`.

**Request Body:**
```json
{
  "media_type": "video",
  "media_id": "VIDEO_ID",
  "mode": "media",
  "note": "Start here"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `media_type` | string | Yes | `audio` or `video` |
| `media_id` | string | Yes | Media primary key (1–100 chars) |
| `mode` | string | No | `media` (default) or `transcription` |
| `note` | string | No | Max 2000 chars |

**Response:** Item object.

**Errors:** `404` trail or media not found; `409` the media is already in the trail in this mode; `422` invalid `media_type`, `mode` or other validation error.

#### PUT /trails/{trail_id}/items/{item_id}

Update the note and/or the done flag. `note: null` clears the note. `completed: true` sets `completed_at` (kept if already set); `completed: false` clears it.

**Request Body:**
```json
{
  "note": "Rewatch at 12:30",
  "completed": true
}
```

**Response:** Item object.

**Errors:** `404` trail or item not found.

#### DELETE /trails/{trail_id}/items/{item_id}

Remove an item; the remaining positions are renumbered.

**Response:**
```json
{
  "message": "Item removido da trilha",
  "id": "c3d4e5f6-a7b8-4c9d-8e0f-1a2b3c4d5e6f"
}
```

**Errors:** `404` trail or item not found.

#### PUT /trails/{trail_id}/order

Reorder items. The list must contain exactly the trail's item IDs, in the new order.

**Request Body:**
```json
{
  "item_ids": ["c3d4e5f6-a7b8-4c9d-8e0f-1a2b3c4d5e6f", "d4e5f6a7-b8c9-4d0e-9f1a-2b3c4d5e6f7a"]
}
```

**Response:** Trail detail.

**Errors:** `400` items missing, extra or repeated; `404` trail not found.

---

### Download Queue

The queue processes audio downloads (`POST /audio/download`, `POST /audio/playlist`).

#### GET /downloads/queue/status

Get queue status.

**Response:**
```json
{
  "total": 5,
  "queued": 2,
  "downloading": 1,
  "completed": 2,
  "failed": 0,
  "cancelled": 0,
  "retrying": 0,
  "active_slots": 1,
  "max_concurrent": 2
}
```

#### GET /downloads/queue/tasks

List queue tasks.

**Query Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| `status` | string | Filter by task status: `queued`, `downloading`, `completed`, `failed`, `cancelled`, `retrying` |
| `audio_id` | string | Only tasks of this audio |

**Response:**
```json
{
  "tasks": [
    {
      "id": "1b6f0c2e-6a4d-4c1e-9d0b-2f3e7a9c8d11",
      "audio_id": "VIDEO_ID",
      "url": "https://www.youtube.com/watch?v=VIDEO_ID",
      "high_quality": true,
      "status": "downloading",
      "priority": 0,
      "created_at": "2024-01-15T10:30:00",
      "started_at": "2024-01-15T10:30:05",
      "completed_at": null,
      "error_message": null,
      "retry_count": 0,
      "max_retries": 3,
      "next_retry_at": null,
      "progress": 45
    }
  ]
}
```

#### POST /downloads/queue/cancel/{task_id}

Cancel a download task.

**Response:**
```json
{
  "success": true,
  "message": "Download TASK_ID cancelado com sucesso"
}
```

**Errors:** `404` task not found.

#### POST /downloads/queue/retry/{task_id}

Put a failed task back in the queue (clears `error_message` and `next_retry_at`).

**Response:**
```json
{
  "success": true,
  "message": "Download TASK_ID recolocado na fila"
}
```

**Errors:** `400` task is not in `failed` state; `404` task not found.

#### DELETE /downloads/queue/cleanup

Remove finished tasks (those with a `completed_at`) older than `max_age_hours` from the in-memory queue.

**Query Parameters:**
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `max_age_hours` | int | `24` | Remove tasks older than this |

**Response:**
```json
{
  "success": true,
  "message": "Limpeza da fila concluída (tasks mais antigas que 24h)"
}
```

---

### Server-Sent Events

#### GET /audio/download-events

SSE stream for real-time download updates. Accepts the token in the `Authorization: Bearer` header (takes precedence) or the `token` query parameter. A missing or invalid token returns `403`.

**Query Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| `token` | string | JWT token |

**Event Types:**
- `connected` - Sent once when the client connects
- `download_started` - Download began
- `download_progress` - Progress update (also used to announce a scheduled automatic retry)
- `download_completed` - Download finished
- `download_error` - Download failed definitively or was cancelled

**Event Format:**
```
event: download_progress
data: {"audio_id": "VIDEO_ID", "event_type": "download_progress", "progress": 45, "message": "Downloading...", "error": null, "timestamp": "2024-01-15T10:30:00"}
```

---

## Error Responses

All errors follow this format:

```json
{
  "detail": "Error message description"
}
```

Pydantic validation errors (`422`) use FastAPI's default format, where `detail` is a list of errors. A few library endpoints also return `422` with a string `detail` (for example `name: null` on update).

### HTTP Status Codes

| Code | Description |
|------|-------------|
| 200 | Success |
| 201 | Created (`POST /categories`, `POST /trails`, `POST /trails/{id}/items`) |
| 206 | Partial Content (Range request on a media stream) |
| 302 | Redirect to an S3 presigned URL (S3-backed media) |
| 400 | Bad Request |
| 401 | Unauthorized (missing, invalid or expired token on regular endpoints; missing token on media streams) |
| 403 | Forbidden (invalid token on media streams; missing or invalid token on the SSE feed) |
| 404 | Not Found |
| 409 | Conflict (duplicate category name or trail item) |
| 416 | Range Not Satisfiable |
| 422 | Validation Error |
| 500 | Internal Server Error |

---

## Rate Limiting

No rate limiting is implemented. For production use, consider adding rate limiting middleware.

## CORS

CORS is enabled for all origins (`*`). Restrict in production.
