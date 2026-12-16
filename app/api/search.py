"""Search by words over the videos of one user: matching, order, where a word was found and matched tags."""

import re
from dataclasses import dataclass
from functools import reduce

from sqlalchemy import (
    Float,
    case,
    exists,
    false,
    func,
    intersect,
    literal,
    literal_column,
    or_,
    select,
    union,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Tag, User, Video, VideoTag
from app.shared.search import PLAIN_SIGNS, SIGNS, normalize, query_words, stem, ts_query
from app.shared.summary import without_label

# The order is the priority of a match; tags have no column of their own.
FIELDS = (("title", (Video.title, Video.ai_title)), ("author", (Video.author,)), ("tag", ()),
          ("summary", (Video.ai_summary,)), ("note", (Video.user_note,)), ("transcript", (Video.transcript,)))
SNIPPET_MAX, SNIPPET_LEAD = 80, 30
TAGS_SHOWN = 3
# Counting stops here: past it the user refines the query, not reads the number.
COUNT_CAP = 1000
# ts_rank of one word is 0.61 in a title, 0.24 by the author, 0.12 in a summary or note, 0.06 in speech.
TAG_BONUS = 0.18
_SIMPLE = literal_column("'simple'::regconfig")


@dataclass(frozen=True)
class Term:
    text: str
    tag: str
    # A "#" term is a whole word or tag name, with "_" in place of spaces, the way cards show them.
    hashed: bool = False


@dataclass
class Found:
    videos: list[Video]
    total: int
    capped: bool
    partial: bool
    truncated: bool
    terms: list[Term]


def _hashed(word: str) -> Term:
    name = word.lstrip("#").strip()
    return Term(name, name.replace(" ", "_").replace("-", "_"), True)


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


def has_tag(user: User, name_matches):
    return exists().where(
        VideoTag.video_id == Video.id, VideoTag.removed.is_(False), Tag.id == VideoTag.tag_id,
        Tag.user_id == user.id, name_matches,
    )


def _name_matches(term: Term):
    name = func.translate(Tag.name, SIGNS, PLAIN_SIGNS)
    return _contains(func.replace(func.replace(name, " ", "_"), "-", "_") if term.hashed else name, term.tag)


def _tsquery(term: Term):
    q = ts_query(term.text, prefix=not term.hashed)
    return func.to_tsquery(_SIMPLE, q) if q else None


def _in_text(term: Term):
    q = _tsquery(term)
    return Video.search_vector.bool_op("@@")(q) if q is not None else false()


def _hits(user: User, term: Term):
    """Select the ids of the user's videos that hold the term in their text or in a tag name."""
    found = select(Video.id).where(Video.user_id == user.id, _in_text(term))
    # An empty needle would match every tag.
    if not term.tag:
        return found
    tagged = (select(VideoTag.video_id).join(Tag, Tag.id == VideoTag.tag_id)
              .where(Tag.user_id == user.id, VideoTag.removed.is_(False), _name_matches(term)))
    return union(found, tagged)


def _has_term(user: User, term: Term):
    return or_(_in_text(term), has_tag(user, _name_matches(term))) if term.tag else _in_text(term)


async def search(s: AsyncSession, user: User, q: str, where: list, limit: int, offset: int) -> Found:
    """Find the videos that hold every word, or if none does, those that hold some; where filters by user and more."""
    terms, truncated = parse(q)
    hits = [_hits(user, t) for t in terms]
    names = [_name_matches(t) for t in terms if t.tag]
    queries = [q for t in terms if (q := _tsquery(t)) is not None]
    rank = func.ts_rank(Video.search_vector, reduce(lambda a, b: a.op("||")(b), queries)) if queries else literal(0.0)
    if names:
        rank = rank + case((has_tag(user, or_(*names)), TAG_BONUS), else_=0.0).cast(Float)
    order = [rank.desc(), Video.created_at.desc(), Video.id.desc()]

    async def count(condition) -> int:
        capped = select(Video.id).where(*where, condition).limit(COUNT_CAP + 1).subquery()
        return (await s.execute(select(func.count()).select_from(capped))).scalar_one()

    one = len(hits) == 1
    condition, partial = Video.id.in_(hits[0] if one else intersect(*hits)), False
    total = await count(condition)
    if not total and not one:
        condition = Video.id.in_(union(*hits))
        total = await count(condition)
        partial = total > 0
        order.insert(0, sum(case((_has_term(user, t), 1), else_=0) for t in terms).desc())
    videos = (await s.execute(
        select(Video).where(*where, condition).order_by(*order).limit(limit).offset(offset))).scalars().all()
    return Found(list(videos), min(total, COUNT_CAP), total > COUNT_CAP, partial, truncated, terms)


def _snippet(value: str, word: re.Pattern) -> str:
    line = " ".join(value.split())
    if len(line) <= SNIPPET_MAX:
        return line
    found = word.search(normalize(line))
    at = found.start() if found else 0
    start = max(0, min(at - SNIPPET_LEAD, len(line) - SNIPPET_MAX + 1))
    head = "…" if start else ""
    end = start + SNIPPET_MAX - len(head)
    return head + (line[start:] if end >= len(line) else line[start : end - 1] + "…")


def _word_at(term: Term):
    """Match the term the way the search vector does: by word start, a "#" term as whole words in any separators."""
    parts = re.findall(r"[^\W_]+", term.text.replace("'", ""))
    if not parts:
        return None
    # The vector drops apostrophes, so one may stand between any two letters of the text; "_" separates words.
    needle = r"[\W_]+".join("'?".join(map(re.escape, part)) for part in parts)
    end = r"(?!'?[^\W_])" if term.hashed else ""
    return re.compile(rf"(?<![^\W_])(?<![^\W_]'){needle}{end}")


def where_found(video: Video, tags: list[str], terms: list[Term]) -> dict | None:
    """Name the best field that holds any term, with the text to show for it."""
    words = {term: _word_at(term) for term in terms}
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
                if value and words[term] and words[term].search(normalize(value)):
                    text = None if field == "title" else value if field == "author" else _snippet(value, words[term])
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
