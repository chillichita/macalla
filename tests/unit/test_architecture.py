"""Architecture rules. Each rule takes a repo-relative path and its source and returns "file:line: problem" strings."""

import ast
import io
import re
import tokenize

import pytest
from conftest import ROOT

# Import prefixes (first matching folder wins) -> app packages that code there must not import.
FORBIDDEN_LAYERS = {
    "app/shared/": ("app.api", "app.bot", "app.worker"),
    "app/db/": ("app.api", "app.bot", "app.worker"),
    "app/config.py": ("app.api", "app.bot", "app.worker"),
    "app/bot/": ("app.db", "app.worker"),
    "app/api/": ("app.bot", "app.worker"),
}
# Heavy or external dependency -> folders allowed to import it.
ALLOWED_IMPORTERS = {
    "faster_whisper": ("app/worker/",),
    "yt_dlp": ("app/worker/",),
    "playwright": ("app/worker/",),
    "anthropic": ("app/worker/",),
}
BOT_TEXTS = "app/bot/messages.py"
FINAL = {"done", "error"}
MAX_LINES = 500
CYRILLIC = re.compile("[Ѐ-ԯ]")
BAD_COMMENT = re.compile(r"\(step|step 1\.|audit|shortcut:|ponytail:|^#\s*(?:---|===)", re.IGNORECASE)


def _imports(path: str, source: str):
    """Yield (line, module, name or None) for every import anywhere in the tree, relative ones resolved."""
    package = path.split("/")[:-1]
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            for a in node.names:
                yield node.lineno, a.name, None
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else []
            module = ".".join(base + ([node.module] if node.module else []))
            for a in node.names:
                yield node.lineno, module, a.name


def _targets(path: str, source: str):
    """Yield (line, dotted target): "from a import b" gives "a.b", so "from app import db" is seen as app.db."""
    for line, module, name in _imports(path, source):
        yield line, f"{module}.{name}" if name else module


def check_layers(path: str, source: str) -> list[str]:
    banned = next((v for k, v in FORBIDDEN_LAYERS.items() if path.startswith(k)), ())
    return sorted({
        f"{path}:{line}: imports {layer}"
        for line, target in _targets(path, source)
        for layer in banned
        if target == layer or target.startswith(layer + ".")
    })


def check_heavy_imports(path: str, source: str) -> list[str]:
    return sorted({
        f"{path}:{line}: imports {top}, allowed only in {', '.join(ALLOWED_IMPORTERS[top])}"
        for line, target in _targets(path, source)
        if (top := target.split(".")[0]) in ALLOWED_IMPORTERS and not path.startswith(ALLOWED_IMPORTERS[top])
    })


def check_bot_texts(path: str, source: str) -> list[str]:
    if not path.startswith("app/bot/") or path == BOT_TEXTS:
        return []
    nodes = list(ast.walk(ast.parse(source)))
    scopes = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    docstrings = {id(n.body[0].value) for n in nodes
                  if isinstance(n, scopes) and n.body and isinstance(n.body[0], ast.Expr)}
    return [
        f"{path}:{n.lineno}: Cyrillic string literal {n.value!r}"
        for n in nodes
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings and CYRILLIC.search(n.value)
    ]


def check_private_imports(path: str, source: str) -> list[str]:
    return [
        f"{path}:{line}: imports private name {name} from {module}"
        for line, module, name in _imports(path, source)
        if name and module.split(".")[0] == "app" and name.startswith("_") and not name.endswith("__")
    ]


def check_final_statuses(path: str, source: str) -> list[str]:
    if path.startswith("app/shared/"):
        return []
    return [
        f'{path}:{n.lineno}: declares its own set of final statuses ("done", "error")'
        for n in ast.walk(ast.parse(source))
        if isinstance(n, (ast.Tuple, ast.List, ast.Set)) and len(n.elts) == 2
        and {e.value for e in n.elts if isinstance(e, ast.Constant)} == FINAL
    ]


def check_comments(path: str, source: str) -> list[str]:
    return [
        f"{path}:{tok.start[0]}: banned comment {tok.string!r}"
        for tok in tokenize.generate_tokens(io.StringIO(source).readline)
        if tok.type == tokenize.COMMENT and BAD_COMMENT.search(tok.string)
    ]


def check_file_length(path: str, source: str) -> list[str]:
    n = len(source.splitlines())
    return [f"{path}:{n}: {n} lines, the limit is {MAX_LINES}"] if n > MAX_LINES else []


# rule -> (folders it scans, how to fix a violation)
RULES = {
    check_layers: (("app",), "Убери импорт: общий код перенеси в app/shared; app/bot ходит за данными в API "
                             "через ApiClient; app/api ставит задачи в очередь по имени (app/shared/jobs.py)."),
    check_heavy_imports: (("app",), "Перенеси код, которому нужна зависимость, в разрешённый пакет. Менять словарь "
                                    "ALLOWED_IMPORTERS в этом тесте можно только с согласия пользователя."),
    check_bot_texts: (("app",), "Перенеси текст в app/bot/texts/ru.toml и uk.toml (вызов t(язык, ключ)); ключевые "
                                "слова, которые бот распознаёт во вводе, остаются в messages.py."),
    check_private_imports: (("app",), "Сделай имя публичным (без начального _) в модуле-источнике или используй "
                                      "его публичный интерфейс."),
    check_final_statuses: (("app",), "Импортируй FINAL_STATUSES из app.shared.schemas."),
    check_comments: (("app", "tests", "migrations"), "Оставь в комментарии только «почему», без ссылок на шаги и "
                     "аудит, без меток и разделителей. Известный предел запиши в local/work/plan_claude_v2.md, "
                     "раздел отложенных доработок."),
    check_file_length: (("app",), "Раздели файл по ответственности, а не по строкам; если файл цельный, спроси "
                                  "пользователя."),
}


@pytest.mark.parametrize("rule", RULES, ids=lambda r: r.__name__)
def test_code_follows_rule(rule):
    folders, how_to_fix = RULES[rule]
    files = [p for folder in folders for p in sorted((ROOT / folder).rglob("*.py"))]
    assert files, f"no files found in {folders}"
    found = [v for p in files for v in rule(p.relative_to(ROOT).as_posix(), p.read_text(encoding="utf-8-sig"))]
    if found:
        pytest.fail("\n".join([*found, "", f"Как исправить: {how_to_fix}"]), pytrace=False)


BAD = [
    (check_layers, "app/shared/x.py", "from app.bot import ui"),
    (check_layers, "app/db/x.py", "import app.api.main"),
    (check_layers, "app/config.py", "from app import worker"),
    (check_layers, "app/bot/x.py", "def f():\n    from app.db.models import Video"),
    (check_layers, "app/bot/x.py", "from ..worker import tasks"),
    (check_layers, "app/api/x.py", "from app.worker.tasks import process_video"),
    (check_heavy_imports, "app/api/x.py", "def f():\n    from anthropic import Anthropic"),
    (check_heavy_imports, "app/bot/x.py", "import faster_whisper"),
    (check_heavy_imports, "app/shared/x.py", "from yt_dlp.utils import DownloadError"),
    (check_heavy_imports, "app/db/x.py", "async def f():\n    import playwright.async_api"),
    (check_bot_texts, "app/bot/x.py", 'x = "да"'),
    (check_bot_texts, "app/bot/x.py", 'def f(n):\n    return f"{n} шт."'),
    (check_bot_texts, "app/bot/sub/x.py", 'WORDS = {"дякую"}'),
    (check_private_imports, "app/bot/x.py", "from app.bot.ui import _b"),
    (check_private_imports, "app/bot/x.py", "def f():\n    from .ui import _b"),
    (check_final_statuses, "app/bot/x.py", 'x = ("done", "error")'),
    (check_final_statuses, "app/api/x.py", 'y = s in ["error", "done"]'),
    (check_final_statuses, "app/worker/x.py", 'FINAL = frozenset({"done", "error"})'),
    (check_comments, "app/x.py", "x = 1  # retry (step 2)"),
    (check_comments, "app/x.py", "# Step 1.4 adds this"),
    (check_comments, "app/x.py", "# audit finding"),
    (check_comments, "app/x.py", "# shortcut: global lock"),
    (check_comments, "app/x.py", "# ponytail: O(n)"),
    (check_comments, "tests/x.py", "# --- helpers"),
    (check_comments, "migrations/x.py", "    # ======"),
    (check_file_length, "app/x.py", "x = 1\n" * (MAX_LINES + 1)),
]


@pytest.mark.parametrize("rule,path,source", BAD, ids=[f"{r.__name__}-{i}" for i, (r, _, _) in enumerate(BAD)])
def test_rule_catches_violation(rule, path, source):
    found = rule(path, source.lstrip(" "))
    assert len(found) == 1 and found[0].startswith(f"{path}:"), found


GOOD = [
    (check_layers, "app/api/x.py", "from app.db.models import Video\nfrom app.shared import jobs"),
    (check_layers, "app/bot/x.py", "from app.dbx import y"),
    (check_heavy_imports, "app/worker/x.py", "def f():\n    from anthropic import Anthropic"),
    (check_bot_texts, "app/bot/x.py", '"""Модуль."""\n# комментарий\ndef f():\n    """Функция."""'),
    (check_bot_texts, "app/bot/messages.py", 'x = "да"'),
    (check_bot_texts, "app/api/x.py", 'x = "да"'),
    (check_private_imports, "app/x.py", "from app import __version__\nfrom other import _x"),
    (check_final_statuses, "app/shared/x.py", 'x = ("done", "error")'),
    (check_final_statuses, "app/bot/x.py", 'x = ("done", "error", "pending")'),
    (check_comments, "app/x.py", 'x = "# audit"'),
    (check_file_length, "app/x.py", "x = 1\n" * MAX_LINES),
]


@pytest.mark.parametrize("rule,path,source", GOOD, ids=[f"{r.__name__}-{i}" for i, (r, _, _) in enumerate(GOOD)])
def test_rule_allows_valid_code(rule, path, source):
    assert rule(path, source) == []
