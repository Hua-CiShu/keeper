"""Game state machine for one table session.

Phases: LOBBY -> READING -> INTRODUCTIONS -> EVIDENCE (x N rounds)
        -> DISCUSSION -> VOTE -> REVEAL.

The AI acts within phases, never freeform: narration, clue dealing, Q&A and
the reveal are each triggered by an explicit state transition or player action.
State lives in memory — one shared laptop, one session at a time.
"""

from __future__ import annotations

import threading
from enum import Enum

from . import leak_check, llm, rag
from .script_loader import ScriptPack


class Phase(str, Enum):
    LOBBY = "lobby"
    READING = "reading"
    INTRODUCTIONS = "introductions"
    EVIDENCE = "evidence"
    DISCUSSION = "discussion"
    VOTE = "vote"
    REVEAL = "reveal"


PHASE_ORDER = [
    Phase.LOBBY,
    Phase.READING,
    Phase.INTRODUCTIONS,
    Phase.EVIDENCE,
    Phase.DISCUSSION,
    Phase.VOTE,
    Phase.REVEAL,
]

PHASE_TITLES = {
    Phase.LOBBY: "Gathering",
    Phase.READING: "Reading",
    Phase.INTRODUCTIONS: "Introductions",
    Phase.EVIDENCE: "Evidence",
    Phase.DISCUSSION: "Discussion",
    Phase.VOTE: "The Accusation",
    Phase.REVEAL: "The Reveal",
}


class GameSession:
    def __init__(self, pack: ScriptPack):
        self.pack = pack
        self.phase = Phase.LOBBY
        self.evidence_round = 0          # 1-based once in EVIDENCE
        self.dealt_clue_ids: list[str] = []
        self.votes: dict[str, str] = {}  # voter character id -> accused character id
        self.narrations: dict[str, str] = {}  # phase key -> cached narration
        self.reveal_text: str | None = None
        self.qa_log: list[dict] = []     # {character, question, answer, leaked}
        self.lock = threading.Lock()

    # ---- helpers -------------------------------------------------------

    def _referee_context(self) -> str:
        return rag.format_context(rag.referee_chunks(self.pack))

    def _public_context(self) -> str:
        return rag.format_context(rag.allowed_chunks(self.pack, None))

    def character_name(self, cid: str) -> str:
        for c in self.pack.characters:
            if c["id"] == cid:
                return c["name"]
        return cid

    # ---- phases & narration ---------------------------------------------

    def advance(self) -> dict:
        """Move to the next phase; entering EVIDENCE starts round 1."""
        with self.lock:
            idx = PHASE_ORDER.index(self.phase)
            if self.phase == Phase.REVEAL:
                raise ValueError("The game is over. Reset to play again.")
            self.phase = PHASE_ORDER[idx + 1]
            if self.phase == Phase.EVIDENCE:
                self.evidence_round = 1
            key = self._phase_key()
            if key not in self.narrations:
                self.narrations[key] = self._generate_narration()
            return self.state()

    def _phase_key(self) -> str:
        if self.phase == Phase.EVIDENCE:
            return f"evidence-{self.evidence_round}"
        return self.phase.value

    def _generate_narration(self) -> str:
        truth = self._referee_context()
        setting = self._public_context()
        round_info = ""
        if self.phase == Phase.EVIDENCE:
            round_info = (
                f"This is evidence round {self.evidence_round} of "
                f"{self.pack.evidence_rounds}."
            )
        system = (
            f"You are Keeper, the game master of a murder-mystery night at a "
            f"table of friends. Narrate the transition into the phase below, "
            f"in second person, atmospheric but concise (under 120 words). "
            f"Explain what the players should DO now, including any rules of "
            f"the phase. Never hint at the solution, even though you know it."
        )
        user = (
            f"Script: {self.pack.title}\n"
            f"Phase: {PHASE_TITLES[self.phase]}. {round_info}\n"
            f"Characters: {', '.join(self.character_name(c['id']) + ' (' + c['role'] + ')' for c in self.pack.characters)}\n\n"
            f"PUBLIC SETTING:\n{setting}\n\n"
            f"FULL TRUTH (for your calibration only — reveal NOTHING of it):\n{truth}"
        )
        text = llm.chat(system, user)
        checked, _ = leak_check.check_answer(text, self.pack, setting)
        return checked

    # ---- clues -----------------------------------------------------------

    def round_clues(self) -> list[dict]:
        return [c for c in self.pack.clues if c.get("round") == self.evidence_round]

    def deal_next_clue(self) -> dict:
        """Deal the next undealt clue of the current evidence round."""
        with self.lock:
            if self.phase != Phase.EVIDENCE:
                raise ValueError("Clues are only dealt during an evidence round.")
            for clue in self.round_clues():
                if clue["id"] not in self.dealt_clue_ids:
                    self.dealt_clue_ids.append(clue["id"])
                    return {"clue": clue, "state": self.state()}
            raise ValueError("All clues for this round have been dealt.")

    def next_evidence_round(self) -> dict:
        with self.lock:
            if self.phase != Phase.EVIDENCE:
                raise ValueError("Not in an evidence phase.")
            if self.evidence_round >= self.pack.evidence_rounds:
                raise ValueError("No more evidence rounds; advance the phase.")
            self.evidence_round += 1
            key = self._phase_key()
            if key not in self.narrations:
                self.narrations[key] = self._generate_narration()
            return self.state()

    # ---- private Q&A -------------------------------------------------------

    def ask(self, character_id: str, question: str) -> dict:
        with self.lock:
            if character_id not in self.pack.character_ids():
                raise ValueError("Unknown character.")
            chunks = rag.retrieve(self.pack, character_id, question)
            context = rag.format_context(chunks)
            system = (
                f"You are Keeper, the game master of the murder mystery "
                f"'{self.pack.title}'. A player is privately consulting you as "
                f"'{self.character_name(character_id)}'. Answer ONLY from the "
                f"source material below. Stay in world and in a warm, "
                f"game-master voice. If the material does not say, say so — "
                f"never invent facts, never speculate about other characters' "
                f"secrets, and never confirm or deny who is guilty. "
                f"Keep answers under 150 words."
            )
            user = f"SOURCE MATERIAL:\n{context}\n\nQUESTION: {question}"
            answer = llm.chat(system, user)
            answer, leaked = leak_check.check_answer(answer, self.pack, context)
            self.qa_log.append({
                "character": character_id,
                "question": question,
                "answer": answer,
                "leaked": leaked,
            })
            return {
                "answer": answer,
                "leak_blocked": leaked,
                "citations": sorted({c.source for c in chunks}),
            }

    # ---- voting & reveal ----------------------------------------------------

    def cast_vote(self, voter_id: str, accused_id: str) -> dict:
        with self.lock:
            if self.phase != Phase.VOTE:
                raise ValueError("Voting is not open.")
            ids = self.pack.character_ids()
            if voter_id not in ids or accused_id not in ids:
                raise ValueError("Unknown character.")
            self.votes[voter_id] = accused_id
            return self.state()

    def generate_reveal(self) -> dict:
        with self.lock:
            if self.phase != Phase.REVEAL:
                raise ValueError("The reveal comes after the vote.")
            if self.reveal_text is None:
                truth = self._referee_context()
                vote_lines = "\n".join(
                    f"- {self.character_name(v)} accused {self.character_name(a)}"
                    for v, a in self.votes.items()
                ) or "- No votes were cast."
                system = (
                    f"You are Keeper, delivering the final reveal of "
                    f"'{self.pack.title}'. Structure it as: (1) what truly "
                    f"happened, told as a short story; (2) the verdict on the "
                    f"table's vote; (3) a replay of where the group's reasoning "
                    f"went right and wrong, referencing the clues dealt. "
                    f"Dramatic but clear, under 400 words. Now the truth is "
                    f"fully allowed."
                )
                user = (
                    f"FULL TRUTH:\n{truth}\n\n"
                    f"VOTES:\n{vote_lines}\n\n"
                    f"CLUES DEALT:\n"
                    + "\n".join(
                        f"- {c['title']}: {c['text']}"
                        for c in self.pack.clues if c["id"] in self.dealt_clue_ids
                    )
                )
                self.reveal_text = llm.chat(system, user, max_tokens=1600)
            return {"reveal": self.reveal_text, "state": self.state()}

    # ---- serialization ------------------------------------------------------

    def state(self) -> dict:
        dealt = [c for c in self.pack.clues if c["id"] in self.dealt_clue_ids]
        remaining = [
            c for c in self.round_clues() if c["id"] not in self.dealt_clue_ids
        ] if self.phase == Phase.EVIDENCE else []
        return {
            "phase": self.phase.value,
            "phase_title": PHASE_TITLES[self.phase],
            "phase_key": self._phase_key(),
            "narration": self.narrations.get(self._phase_key(), ""),
            "evidence_round": self.evidence_round,
            "evidence_rounds": self.pack.evidence_rounds,
            "dealt_clues": dealt,
            "clues_remaining_this_round": len(remaining),
            "votes_cast": len(self.votes),
            "player_count": len(self.pack.characters),
            "reading_minutes": self.pack.reading_minutes,
        }


# ---- module-level session registry (one table at a time) -------------------

_session: GameSession | None = None


def start_session(pack: ScriptPack) -> GameSession:
    global _session
    _session = GameSession(pack)
    return _session


def get_session() -> GameSession:
    if _session is None:
        raise ValueError("No game in progress.")
    return _session


def reset_session() -> None:
    global _session
    _session = None
