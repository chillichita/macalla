# Macalla

Архив видео из TikTok. Ссылку присылают Telegram-боту или в API, дальше воркер скачивает ролик, расшифровывает речь, делает краткое резюме с тегами и сохраняет запись в Postgres. Архив можно искать и редактировать (теги, заметки, удаление, повтор) через бота и API.

## Сервисы

```mermaid
flowchart LR
    TG([Telegram]) <--> bot
    bot -->|HTTP| api
    api -->|читает и пишет| postgres[(postgres)]
    api -->|задача RQ| redis[(redis)]
    redis -->|задача| worker
    worker -->|результат| postgres
    worker -->|событие в Redis Stream| redis
    redis -->|событие| bot
```

| Сервис | Что делает |
|---|---|
| `api` | FastAPI на `127.0.0.1:8000`: принимает ссылки, отдаёт и меняет записи, ставит задачи в очередь |
| `worker` | RQ-воркер (очередь `macalla-tasks`): обрабатывает видео |
| `bot` | Telegram-бот на aiogram: общается с API, присылает карточки результата |
| `postgres` | база данных (образ `pgvector/pgvector:pg17`) |
| `redis` | очередь задач, поток событий, служебное состояние воркера и бота |

### Путь видео

1. Бот отправляет ссылку в `POST /api/links`. API проверяет, что хост принадлежит TikTok, создаёт запись (дубликат у того же пользователя не создаётся) и ставит задачу в очередь.
2. Воркер скачивает ролик (yt-dlp).
3. Извлекает аудио (ffmpeg).
4. Расшифровывает речь (faster-whisper).
5. Делает резюме и теги (Anthropic, по умолчанию `claude-haiku-5-5`).
6. Сохраняет результат в Postgres: `done` или `error` с кодом причины.
7. Публикует событие в Redis Stream, бот читает его и присылает карточку.

Запасное скачивание через Playwright пока есть только в `probe.py` (отдельный локальный прогон пайплайна без БД, API и бота), в воркер оно ещё не перенесено.

## Быстрый старт (Windows, PowerShell)

Нужны Python 3.12 или новее и Docker Desktop.

```powershell
py -3 -m venv .venv; .venv\Scripts\Activate.ps1
pip install -r requirements/all.txt

Copy-Item .env.example .env              # заполните DB_PASSWORD, API_KEY, ANTHROPIC_API_KEY, ALLOWED_USER_IDS (с пустым списком API и бот никого не пускают); для бота ещё TELEGRAM_BOT_TOKEN

docker compose up postgres redis -d      # открывает 127.0.0.1:5432 и 127.0.0.1:6379
alembic upgrade head                     # миграции применяются вручную
docker compose up --build -d             # все 5 сервисов
```

API отвечает на `GET http://127.0.0.1:8000/health`. В адресах внутри `.env` используйте `127.0.0.1`, а не `localhost`: с Docker Desktop на Windows подключения к `localhost` могут зависать на несколько секунд.

На сервере запускайте только базовый файл, тогда порты Postgres и Redis не публикуются:

```powershell
docker compose -f docker-compose.yml up -d
```

## Тесты

```powershell
pip install -r requirements/dev.txt
```

| Уровень | Команда | Что нужно |
|---|---|---|
| unit | `python -m pytest tests/unit` (то же, что `-m "not docker"`) | ничего внешнего |
| integration | `python -m pytest tests/integration` | запущенный Postgres (`docker compose up postgres -d`); тесты создают одноразовые базы. Без Postgres они пропускаются |
| e2e | `python -m pytest tests/e2e` | Docker Desktop и заполненный `.env`; собирает и поднимает стек, после прогона останавливает его, включая Postgres |

Метки `docker` (integration и e2e) и `slow` (e2e) ставятся по папке в `tests/conftest.py`. Запускайте integration и e2e отдельными командами.
