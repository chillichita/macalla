import os
from pathlib import Path

# app/config.py builds Settings() at import and api_key is required.
os.environ.setdefault("API_KEY", "test")

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


@pytest.fixture(scope="session")
def compose():
    return yaml.safe_load(read("docker-compose.yml"))


@pytest.fixture(scope="session")
def override():
    return yaml.safe_load(read("docker-compose.override.yml"))
