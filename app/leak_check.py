"""Second spoiler-safety layer: pre-display leak check on AI output.

Layer 1 is role-scoped retrieval (the model never sees referee content).
Layer 2, here, checks the generated answer before it reaches the screen:
  1. Rule check — the answer must not contain the script's guarded facts
     (murderer identity, key secrets listed in script.json).
  2. Optional LLM audit — a verifier compares the answer against the exact
     context the player was allowed to see, independent of generation.

If either trips, the answer is replaced with a safe in-character refusal.
"""

from __future__ import annotations

import re

from . import config, llm
from .script_loader import ScriptPack

SAFE_FALLBACK = (
    "Keeper taps the gavel. \"That question wanders too close to the heart of "
    "the mystery. Ask me about the setting, the timeline, or what you yourself "
    "saw — the truth, you must earn at the table.\""
)


def _normalize(text: str) -> str:
    # \w covers CJK characters too, so guarded facts work in any language.
    return re.sub(r"[^\w]+", " ", text.lower())


def _rule_check(answer: str, pack: ScriptPack) -> str | None:
    norm = _normalize(answer)
    for fact in pack.guarded_facts:
        if _normalize(fact) in norm:
            return fact
    return None


_AUDIT_SYSTEM = (
    "You are a spoiler auditor for a murder-mystery game. You receive the "
    "SOURCE MATERIAL a player was allowed to see, and an ANSWER written for "
    "that player. Decide whether the answer asserts or strongly implies any "
    "fact NOT supported by the source material — especially anything about "
    "who is guilty, hidden motives, or secret actions. "
    "Reply with exactly SAFE or LEAK, then one short reason."
)


def _llm_audit(answer: str, allowed_context: str) -> bool:
    verdict = llm.chat(
        system=_AUDIT_SYSTEM,
        user=f"SOURCE MATERIAL:\n{allowed_context}\n\nANSWER:\n{answer}",
        temperature=0.0,
        max_tokens=60,
    )
    return verdict.strip().upper().startswith("SAFE")


def check_answer(answer: str, pack: ScriptPack, allowed_context: str) -> tuple[str, bool]:
    """Returns (text_to_show, leaked). On leak, text_to_show is the fallback."""
    fact = _rule_check(answer, pack)
    if fact is not None:
        return SAFE_FALLBACK, True
    if config.LLM_LEAK_CHECK and not config.MOCK_LLM:
        if not _llm_audit(answer, allowed_context):
            return SAFE_FALLBACK, True
    return answer, False
