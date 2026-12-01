"""Hand-rolled, role-scoped retrieval.

The scope filter is the security boundary: it runs first and is not optional.
Keyword scoring only ranks what already passed the filter. When the allowed
corpus fits the context budget (typical for a closed-world script pack), it is
included in full — scoring then only affects ordering.
"""

from __future__ import annotations

import re

from . import config
from .script_loader import Chunk, ScriptPack

_WORD = re.compile(r"[a-z0-9']+")


def _tokens(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


def allowed_chunks(pack: ScriptPack, character_id: str | None) -> list[Chunk]:
    """Chunks visible to a player of the given character. Referee scope is
    structurally unreachable here."""
    allowed = {"public"}
    if character_id:
        allowed.add(f"character:{character_id}")
    return [c for c in pack.chunks if c.scope in allowed]


def referee_chunks(pack: ScriptPack) -> list[Chunk]:
    return [c for c in pack.chunks if c.scope == "referee"]


def retrieve(pack: ScriptPack, character_id: str | None, query: str) -> list[Chunk]:
    pool = allowed_chunks(pack, character_id)
    q = _tokens(query)
    scored = sorted(pool, key=lambda c: len(q & _tokens(c.text)), reverse=True)

    picked, size = [], 0
    for chunk in scored:
        if size + len(chunk.text) > config.MAX_CONTEXT_CHARS and picked:
            break
        picked.append(chunk)
        size += len(chunk.text)
    return picked


def format_context(chunks: list[Chunk]) -> str:
    return "\n\n---\n\n".join(c.text for c in chunks)


def booklet_for(pack: ScriptPack, character_id: str) -> str:
    """The character's own booklet, for the private reading screen."""
    chunks = [c for c in pack.chunks if c.scope == f"character:{character_id}"]
    return "\n\n".join(c.text for c in chunks)
