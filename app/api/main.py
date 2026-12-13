from fastapi import FastAPI

from app.api import ask, deferred, errors, prefs, voice
from app.api.routes import router
from app.config import settings
from app.shared.logs import setup_logging

setup_logging()
if not settings.api_key:
    raise RuntimeError("API_KEY is not set")

docs = settings.docs_enabled
app = FastAPI(
    title="Macalla API", version="0.1.0",
    docs_url="/docs" if docs else None, redoc_url="/redoc" if docs else None, openapi_url="/openapi.json" if docs else None,
)
errors.register(app)
app.include_router(router)
app.include_router(ask.router)
app.include_router(voice.router)
app.include_router(prefs.router)
app.include_router(deferred.router)


@app.get("/health")
async def health():
    return {"status": "ok"}
