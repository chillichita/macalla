"""Search by words over the videos of one user: matching, order, where a word was found and matched tags."""

from dataclasses import dataclass

from sqlalchemy import and_, case, exists, false, func, literal_column, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import SEARCH_EXPR, Tag, User, Video, VideoTag
from app.shared.search import PLAIN_SIGNS, SIGNS, normalize, query_words, stem
from app.shared.summary import LABEL_PATTERN, without_label

# The order is the priority of a match; tags have no column of their own.
FIELDS = (("title", (Video.title, Video.ai_title)), ("author", (Video.author,)), ("tag", ()),
          ("summary", (Video.ai_summary,)), ("note", (Video.user_note,)), ("transcript", (Video.transcript,)))
SNIPPET_MAX, SNIPPET_LEAD = 80, 30
TAGS_SHOWN = 3


@dataclass(frozen=True)
class Term:
    text: str
    tag: str
    # A "#" term compares tag names with "_" in place of spaces, the way cards show them.
    hashed: bool = False


@dataclass
class Found:
    videos: list[Video]
    total: int
    partial: bool
    truncated: bool
    terms: list[Term]


def _hashed(word: str) -> Term:
    return Term(word, word.lstrip("#").strip().replace(" ", "_").replace("-", "_"), True)


def parse(q: str) -> tuple[list[Term], bool]:
    """Return the terms of a query and whether some words were dropped."""
    # A query that starts with "#" is one tag name, which may hold spaces.
    if q.startswith("#"):
        return [_hashed(normalize(q))], False
    words, truncated = query_words(q)
    if not words:
        return [Term(normalize(q), normalize(q))], False
    terms = [_hashed(w) if w.startswith("#") else Term(stem(w), stem(w)) for w in words]
    return list(dict.fromkeys(terms)), truncated


def _contains(column, text: str):
    esc = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return column.ilike(f"%{esc}%", escape="\\")


def _plain(column):
    # The source label of a summary is not something the user can be looking for.
    if column is Video.ai_summary:
        column = func.regexp_replace(column, LABEL_PATTERN, "")
    return func.translate(column, SIGNS, PLAIN_SIGNS)


def has_tag(user: User, name_matches):
    return exists().where(
        VideoTag.video_id == Video.id, VideoTag.removed.is_(False), Tag.id == VideoTag.tag_id,
        Tag.user_id == user.id, name_matches,
    )


def _name_matches(term: Term):
    name = _plain(Tag.name)
    return _contains(func.replace(func.replace(name, " ", "_"), "-", "_") if term.hashed else name, term.tag)


def _any_field(user: User, term: Term):
    match = _contains(literal_column(SEARCH_EXPR), term.text)
    # An empty needle would match every tag.
    return or_(match, has_tag(user, _name_matches(term))) if term.tag else match


def _in_field(user: User, columns: tuple, terms: list[Term]):
    if columns:
        return or_(*[_contains(_plain(column), t.text) for column in columns for t in terms])
    names = [_name_matches(t) for t in terms if t.tag]
    return has_tag(user, or_(*names)) if names else false()


async def search(s: AsyncSession, user: User, q: str, where: list, limit: int, offset: int) -> Found:
    """Find the videos that hold every word, or if none does, those that hold some; where filters by user and more."""
    terms, truncated = parse(q)
    hits = [_any_field(user, t) for t in terms]
    rank = case(*[(_in_field(user, columns, terms), i) for i, (_, columns) in enumerate(FIELDS)], else_=len(FIELDS))
    order = [rank, Video.created_at.desc(), Video.id.desc()]

    async def count(condition) -> int:
        return (await s.execute(select(func.count()).select_from(Video).where(*where, condition))).scalar_one()

    condition, partial = and_(*hits), False
    total = await count(condition)
    if not total and len(terms) > 1:
        condition = or_(*hits)
        total = await count(condition)
        partial = total > 0
        order.insert(0, sum(case((hit, 1), else_=0) for hit in hits).desc())
    videos = (await s.execute(
        select(Video).where(*where, condition).order_by(*order).limit(limit).offset(offset))).scalars().all()
    return Found(list(videos), total, partial, truncated, terms)


def _snippet(value: str, needle: str) -> str:
    line = " ".join(value.split())
    if len(line) <= SNIPPET_MAX:
        return line
    at = normalize(line).find(needle)
    start = max(0, min(at - SNIPPET_LEAD, len(line) - SNIPPET_MAX + 1))
    head = "…" if start else ""
    end = start + SNIPPET_MAX - len(head)
    return head + (line[start:] if end >= len(line) else line[start : end - 1] + "…")


def where_found(video: Video, tags: list[str], terms: list[Term]) -> dict | None:
    """Name the best field that holds any term, with the text to show for it."""
    for field, columns in FIELDS:
        for term in terms:
            if not columns:
                for name in tags if term.tag else []:
                    shown = normalize(name).replace(" ", "_").replace("-", "_") if term.hashed else normalize(name)
                    if term.tag in shown:
                        return {"field": field, "text": name}
            for column in columns:
                value = getattr(video, column.key)
                if value and column is Video.ai_summary:
                    value = without_label(value)
                if value and term.text in normalize(value):
                    text = None if field == "title" else value if field == "author" else _snippet(value, term.text)
                    return {"field": field, "text": text}
    return None


def tag_counts(user: User, *filters):
    """Select (name, number of videos) of the user's tags that are on a video, the most used first."""
    uses = func.count()
    return (
        select(Tag.name, uses)
        .join(VideoTag, VideoTag.tag_id == Tag.id)
        .join(Video, Video.id == VideoTag.video_id)
        .where(Tag.user_id == user.id, Video.user_id == user.id, VideoTag.removed.is_(False), *filters)
        .group_by(Tag.id, Tag.name).order_by(uses.desc(), Tag.name)
    )


async def matched_tags(s: AsyncSession, user: User, terms: list[Term]) -> list[dict]:
    """Return the most used tags whose name holds a term, counted over all videos of the user."""
    names = [_name_matches(t) for t in terms if t.tag]
    if not names:
        return []
    rows = (await s.execute(tag_counts(user, or_(*names)).limit(TAGS_SHOWN))).all()
    return [{"name": name, "count": n} for name, n in rows]
