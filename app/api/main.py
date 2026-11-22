from fastapi import FastAPI

from app.config import settings

if not settings.api_key:
    raise RuntimeError("API_KEY is not set")

app = FastAPI(title="Macalla API", version="0.1.0")


@app.get("/health")
async def health():
    return {"status": "ok"}