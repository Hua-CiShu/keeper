"""Loads a script pack from disk into typed, scope-tagged knowledge chunks.

Pack layout:
    scripts_pack/<script_id>/
        script.json              metadata: characters, clues, guarded facts, murderer
        public/*.md              scope "public"            — known to everyone
        characters/<cid>.md      scope "character:<cid>"   — that character's private booklet
        referee/*.md             scope "referee"            — the truth; never served to players

Scope filtering happens here and in rag.py, server-side. The referee scope is
only ever read by the narrator/reveal paths, never by the player Q&A path.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

PACKS_ROOT = Path(__file__).resolve().parent.parent / "scripts_pack"


@dataclass
class Chunk:
    id: str
    text: str
    scope: str  # "public" | "referee" | "character:<cid>"
    source: str


@dataclass
class ScriptPack:
    id: str
    title: str
    tagline: str
    reading_minutes: int
    characters: list[dict]
    clues: list[dict]
    evidence_rounds: int
    guarded_facts: list[str]
    murderer: str
    vote_question: str = "Who is the murderer?"
    premise: str = ""
    dm_identity: str = ""
    dm_voice: str = ""
    chunks: list[Chunk] = field(default_factory=list)

    def character_ids(self) -> list[str]:
        return [c["id"] for c in self.characters]


def _chunk_markdown(text: str, scope: str, source: str, prefix: str) -> list[Chunk]:
    """Split a markdown file into chunks on '## ' headings."""
    parts = re.split(r"(?m)^(?=## )", text.strip())
    chunks = []
    for i, part in enumerate(parts):
        part = part.strip()
        if part:
            chunks.append(Chunk(id=f"{prefix}-{i}", text=part, scope=scope, source=source))
    return chunks


def load_pack(script_id: str) -> ScriptPack:
    root = PACKS_ROOT / script_id
    meta = json.loads((root / "script.json").read_text(encoding="utf-8"))

    pack = ScriptPack(
        id=script_id,
        title=meta["title"],
        tagline=meta.get("tagline", ""),
        reading_minutes=meta.get("reading_minutes", 8),
        characters=meta["characters"],
        clues=meta.get("clues", []),
        evidence_rounds=meta.get("evidence_rounds", 2),
        guarded_facts=meta.get("guarded_facts", []),
        murderer=meta["murderer"],
        vote_question=meta.get("vote_question", "Who is the murderer?"),
        premise=meta.get("premise", ""),
        dm_identity=meta.get("dm_identity", ""),
        dm_voice=meta.get("dm_voice", ""),
    )

    for md in sorted((root / "public").glob("*.md")):
        pack.chunks += _chunk_markdown(
            md.read_text(encoding="utf-8"), "public", md.name, f"public-{md.stem}"
        )
    for md in sorted((root / "characters").glob("*.md")):
        cid = md.stem
        pack.chunks += _chunk_markdown(
            md.read_text(encoding="utf-8"), f"character:{cid}", md.name, f"char-{cid}"
        )
    for md in sorted((root / "referee").glob("*.md")):
        pack.chunks += _chunk_markdown(
            md.read_text(encoding="utf-8"), "referee", md.name, f"referee-{md.stem}"
        )

    valid = set(pack.character_ids())
    for clue in pack.clues:
        owner = clue.get("owner")
        if owner and owner not in valid:
            raise ValueError(f"Clue {clue.get('id')} has unknown owner '{owner}'")
    if pack.murderer not in valid:
        raise ValueError(f"Murderer '{pack.murderer}' is not a character id")
    return pack


def list_packs() -> list[dict]:
    out = []
    if not PACKS_ROOT.exists():
        return out
    for d in sorted(PACKS_ROOT.iterdir()):
        if (d / "script.json").exists():
            meta = json.loads((d / "script.json").read_text(encoding="utf-8"))
            out.append({
                "id": d.name,
                "title": meta["title"],
                "tagline": meta.get("tagline", ""),
                "player_count": len(meta["characters"]),
            })
    return out
