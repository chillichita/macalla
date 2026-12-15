# Macalla

A personal archive of TikTok and Instagram videos. Send a link, get back what was said.

*Macalla* is Irish for "echo": the echo of what was said in your saved videos.

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12-3776ab?logo=python&logoColor=white">
  <img src="https://img.shields.io/badge/FastAPI-0.165-009688?logo=fastapi&logoColor=white">
  <img src="https://img.shields.io/badge/aiogram-3-26a5e4?logo=telegram&logoColor=white">
  <img src="https://img.shields.io/badge/PostgreSQL-17-4169e1?logo=postgresql&logoColor=white">
  <img src="https://img.shields.io/badge/Redis-7%20%2B%20RQ-dc382d?logo=redis&logoColor=white">
  <img src="https://img.shields.io/badge/faster--whisper-local-5b7a5e">
  <img src="https://img.shields.io/badge/AI-Claude%20Haiku%205.5-d97757?logo=anthropic&logoColor=white">
  <img src="https://img.shields.io/badge/Docker-Compose-2496ed?logo=docker&logoColor=white">
  <img src="https://img.shields.io/badge/License-All%20rights%20reserved-lightgrey.svg">
</p>

## Table of Contents

- [The Problem](#the-problem)
- [Key Features](#key-features)
- [Tech Stack](#tech-stack)
- [Architecture](#architecture)
- [API](#api)
- [Project Structure](#project-structure)
- [Getting Started](#getting-started)
- [Tests](#tests)
- [Process & Learnings](#process--learnings)
- [Future Ideas](#future-ideas)
- [License](#license)

## The Problem

Friends send me TikTok links in Telegram faster than I can watch them. They piled up, and I couldn't find an app that keeps an archive of links and takes them straight from Telegram.

So I built one: forward a link to the bot, and it replies with a short summary and tags. Later, any message to the bot is a search.

> `https://vm.tiktok.com/...` → #45 · "Pasta in 10 minutes" · summary · `#recipe` `#pasta`

**The hard part: messy speech.** Local Whisper struggles with Ukrainian, surzhyk and songs, and many videos have no speech at all. So the summary names its source (speech, description or both) and flags badly recognised speech. Search covers every field, ignores word endings and drops filler words.

## Key Features

- **Link intake**: up to 50 TikTok or Instagram links in one message, the ones over 10 a minute wait in a queue that survives restarts; short links, `m.`/`www.` hosts and tracking parameters all resolve to one video, so the same video is never stored twice.
- **Local transcription**: faster-whisper runs on your machine, no audio leaves it. The video file is deleted after processing, success or failure.
- **AI summary and tags**: Claude Haiku 5.5 writes an "about" line plus 3-7 points when the video has advice or facts, a short title and 3-5 tags that prefer tags you already use.
- **Search by plain text**: any message without a link is a search over all fields. All words must match; if none match together, videos matching some of them are shown, best first. Each result says where it matched.
- **Tags and filters**: a tag screen with counters, filters by status (all, in progress, errors).
- **Ask the archive**: `/ask` answers a question from your summaries, tags and notes and cites video numbers, which are checked against the database.
- **Voice commands**: a voice message up to 30 s becomes a search or a question by its first word. Audio is never kept.
- **Editing**: tags, a personal note, delete, retry a failed video, from a button or a command alike.
- **Progress**: the "accepted" message updates as the video is downloaded, transcribed and summarised.
- **Languages**: Russian, Ukrainian and English; one setting for the bot and new summaries (`/language`).
- **Private by default**: a whitelist of Telegram ids; strangers get no reply and create no data.

## Tech Stack

**Bot:** aiogram 3 (long polling), FSM state in Redis

**API:** FastAPI · async SQLAlchemy 2 + asyncpg · Pydantic v2 · pydantic-settings

**Worker:** RQ · yt-dlp · ffmpeg · faster-whisper · Anthropic SDK (`claude-haiku-5-5`) · sync SQLAlchemy + psycopg 3

**Database:** PostgreSQL 17 (`pgvector/pgvector:pg17`) · Alembic · full-text search index

**Queue and events:** Redis 7 · RQ jobs · Redis Streams

**Testing:** pytest (unit, integration against real Postgres, e2e against the live compose stack) · ruff

## Architecture

```mermaid
flowchart LR
    TG([Telegram]) <--> bot
    bot -->|HTTP| api
    api -->|read / write| postgres[(postgres)]
    api -->|RQ job| redis[(redis)]
    redis -->|job| worker
    worker -->|result| postgres
    worker -->|event, Redis Stream| redis
    redis -->|event| bot
```

| Service | What it does |
|---|---|
| `api` | FastAPI on `127.0.0.1:8000`: accepts links, reads and edits records, enqueues jobs |
| `worker` | RQ worker (queue `macalla-tasks`): processes videos. A second worker process on its own queue answers questions and voice commands, so they never wait behind videos |
| `bot` | aiogram bot: talks to the API, sends result cards |
| `postgres` | the single source of truth |
| `redis` | job queue, event stream, worker and bot state |

### The path of one video

1. The bot sends the link to `POST /api/links`. The API checks that the host is TikTok or Instagram, creates the record (no duplicate for the same user) and enqueues a job.
2. The worker downloads the video (yt-dlp).
3. Extracts the audio (ffmpeg).
4. Transcribes it (faster-whisper).
5. Writes the summary, title and tags (Anthropic).
6. Saves the result to Postgres: `done`, or `error` with a reason code.
7. Publishes an event to a Redis Stream; the bot reads it and edits the "accepted" message into a card.

The bot holds no business logic: it only calls the API. The model key lives in the worker only.

## API

Every request needs the `X-Api-Key` header; the bot also sends the user's Telegram id. Every query is filtered by user.

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/health` | Health check |
| POST | `/api/links` | Add a TikTok or Instagram link (10 per minute) |
| GET | `/api/videos` | List videos: pagination, status filter, word search |
| GET | `/api/videos/{id}` | Get one video |
| PATCH | `/api/videos/{id}/tags` | Add or remove tags |
| PATCH | `/api/videos/{id}/note` | Set the personal note |
| DELETE | `/api/videos/{id}` | Delete a video |
| POST | `/api/videos/{id}/retry` | Queue a failed video again |
| POST | `/api/videos/{id}/notified` | Mark the result card as delivered |
| GET | `/api/tags` | The user's tags with counters |
| POST | `/api/ask` | Ask the archive a question |

## Project Structure

```
macalla/
├── app/
│   ├── api/                  → FastAPI app, routes, search query
│   ├── bot/                  → aiogram bot: handlers, screens, texts
│   ├── worker/               → RQ tasks and the download → transcribe → summarise pipeline
│   ├── db/                   → SQLAlchemy models and sessions
│   ├── shared/               → schemas and rules shared by all services
│   └── config.py             → settings from the environment
├── migrations/               → Alembic migrations
├── tests/                    → unit/, integration/ (Postgres), e2e/ (live stack)
├── requirements/             → per-image requirements and pinned constraints
├── Dockerfile.api | .bot | .worker
├── docker-compose.yml        → the full stack, no data-store ports
├── docker-compose.override.yml → dev: publishes Postgres and Redis on 127.0.0.1
├── probe.py                  → standalone pipeline run, no DB/API/bot
├── LICENSE                   → all rights reserved, evaluation only
└── README.md
```

## Getting Started

### Prerequisites

- Python 3.12+
- Docker Desktop
- A Telegram bot token from [@BotFather](https://t.me/BotFather) and an Anthropic API key

### Quick start (Docker)

```powershell
py -3 -m venv .venv; .venv\Scripts\Activate.ps1
pip install -r requirements/all.txt

Copy-Item .env.example .env              # fill in DB_PASSWORD, API_KEY, ANTHROPIC_API_KEY,
                                         # ALLOWED_USER_IDS and TELEGRAM_BOT_TOKEN
docker compose up postgres redis -d      # publishes 127.0.0.1:5432 and 127.0.0.1:6379
alembic upgrade head                     # migrations are applied manually
docker compose up --build -d             # the full stack
```

Compose refuses to start without the secrets. With an empty `ALLOWED_USER_IDS` the API and the bot let nobody in. Without `TELEGRAM_BOT_TOKEN` the bot exits and restarts in a loop.

The API answers at `http://127.0.0.1:8000/health`. Use `127.0.0.1`, not `localhost`, in `.env`: with Docker Desktop on Windows every new connection to `localhost` can stall for seconds.

### On a server

Run the base file only, so Postgres and Redis publish no ports:

```powershell
docker compose -f docker-compose.yml up -d
```
Compose does not run migrations. To update a running server: back it up, then

```bash
git pull --ff-only origin main
docker compose -f docker-compose.yml up --build -d
docker compose -f docker-compose.yml run --rm \
  -v "$PWD/alembic.ini:/app/alembic.ini:ro" -v "$PWD/migrations:/app/migrations:ro" \
  worker sh -c "alembic upgrade head && alembic current"
docker compose -f docker-compose.yml ps
```

### Local development

```powershell
pip install -r requirements/dev.txt
docker compose up postgres redis -d
alembic upgrade head
python -m uvicorn app.api.main:app --reload     # API on :8000
```

## Tests

| Level | Command | Needs |
|---|---|---|
| unit | `python -m pytest -m "not docker"` | nothing external |
| integration | `python -m pytest tests/integration` | Postgres running (`docker compose up postgres -d`); tests create throwaway databases and are skipped without Postgres |
| e2e | `python -m pytest tests/e2e` | Docker Desktop and a filled `.env`; builds and starts the stack, then stops it |

Lint: `ruff check app tests migrations`. Architecture rules (which layer may import what) are tests too: `tests/unit/test_architecture.py`. Run integration and e2e as separate commands.

## Backups

A backup is a `pg_dump` file encrypted with [age](https://github.com/FiloSottile/age) for a public recipient key. Create the key pair once with `age-keygen -o key.txt` (add `-pq` for a post-quantum key, which needs age 1.3+). Keep `key.txt` off the server, outside the repository and away from the copies: the server only needs the public recipient.

**Server (Linux):** `scripts/backup.sh` dumps the database from the Postgres container, encrypts it, writes it to a mounted backup disk and keeps the newest 14 copies. It refuses to run when the disk is not mounted. Run it daily from cron.

**Second copy (Windows, PowerShell 7.4+):** `scripts\pull-server-backup.ps1` copies new backups from the server over SSH (a dedicated key) into a cloud-synced folder and keeps 30. Run it from Task Scheduler at logon and daily.

**Check a copy:** restore it into a throwaway container; the working database is not touched.

```powershell
scripts\restore-check.ps1 -Backup <file.dump.age> -KeyFile key.txt
```

`scripts\backup.ps1` does the same dump for a local Docker stack on Windows (`-Target <synced folder> -Recipient <public key>`, keeps 7 copies).

## Process & Learnings

- **Postgres is the truth, Redis is only transport**: a job lost with Redis is not a lost video. On worker start, rows stuck in `pending` or `processing` are queued again from their status.
- **A link is not an identity**: the same TikTok video arrives as `vm.tiktok.com` short links, mobile hosts and URLs with tracking parameters. The duplicate key is a hash of the video id taken after the redirect, unique per user.
- **Every outside input is hostile until checked**: only TikTok and Instagram hosts are fetched, and the final host is checked again after a redirect; yt-dlp and ffmpeg get argument lists, never a shell string; the transcript is passed to the model as data, with a fixed JSON output schema.
- **Each service gets only its own secrets**: compose passes variables one by one instead of a shared `env_file`; the worker has no API key, the API has no model key.
- **Two drivers on purpose**: the API is async (asyncpg); the worker is sync (psycopg) and creates its engine per job, because RQ forks a process for each job.
- **Local speech recognition is the weak spot**: songs, surzhyk and silent videos taught the summary to name its source and to admit when the speech was not understood.
- **A bot is a UI**: no dead ends after any message, one action behaves the same from a button and a command, and every command is visible in the menu.

## Future Ideas

- [ ] Playwright download fallback when yt-dlp is blocked
- [ ] Measure cost and quality on real links; tune the Whisper model
- [ ] Photo posts
- [ ] Import from TikTok, Telegram and Viber exports
- [x] Encrypted database backups (see Backups)
- [ ] Telegram Mini App for browsing and editing
- [ ] Semantic search with embeddings (pgvector)
- [x] Instagram as a second source (video posts and Reels)
- [ ] YouTube as a new source
- [ ] Cloud transcription presets and a monthly spending cap

## License

© 2026 Pozhytkova Polina. All rights reserved. The code is published for viewing and evaluation only: copying, changing or reusing it needs written permission. See [LICENSE](LICENSE).
