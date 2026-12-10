"""Game state machine for one table session.

Phases: LOBBY -> READING -> INTRODUCTIONS -> EVIDENCE (x N rounds)
        -> DISCUSSION -> VOTE -> REVEAL.

The AI acts within phases, never freeform: narration, clue dealing, table
talk, private Q&A and the reveal are each triggered by an explicit state
transition or player action. State lives in memory — one shared laptop,
one session at a time.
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

# Phases where the whole table may address Keeper out loud.
TABLE_TALK_PHASES = {Phase.INTRODUCTIONS, Phase.EVIDENCE, Phase.DISCUSSION}

DM_PERSONA = (
    "You are Keeper, the game master of the murder mystery '{title}' — a "
    "warm, theatrical host sitting at the table with the players. You know "
    "the whole truth. You may tease, deflect, dramatize red herrings and "
    "play down what actually matters; you NEVER state or strongly imply who "
    "is guilty or how the crime was committed, and you never invent evidence "
    "that does not exist in the material given to you. If pressed directly "
    "for the answer, deflect in character."
)


class GameSession:
    def __init__(self, pack: ScriptPack):
        self.pack = pack
        self.phase = Phase.LOBBY
        self.evidence_round = 0          # 1-based once in EVIDENCE
        self.dealt_clue_ids: list[str] = []
        self.clue_comments: dict[str, str] = {}  # clue id -> cached DM comment
        self.votes: dict[str, str] = {}  # voter character id -> accused character id
        self.narrations: dict[str, str] = {}     # phase key -> cached narration
        self.reveal_text: str | None = None
        self.qa_log: list[dict] = []     # private booth: {character, question, answer, leaked}
        self.table_log: list[dict] = []  # public channel: {speaker: "table"|"keeper", text}
        self.lock = threading.Lock()

    # ---- helpers -------------------------------------------------------

    def _referee_context(self) -> str:
        return rag.format_context(rag.referee_chunks(self.pack))

    def _public_context(self) -> str:
        return rag.format_context(rag.allowed_chunks(self.pack, None))

    def _table_context(self) -> str:
        """Everything the whole table may hear: public material + dealt clues."""
        dealt = "\n".join(
            f"- {c['title']}: {c['text']}"
            for c in self.pack.clues if c["id"] in self.dealt_clue_ids
        )
        base = self._public_context()
        if dealt:
            base += f"\n\n---\n\n## Evidence dealt so far\n{dealt}"
        return base

    def _persona(self) -> str:
        base = DM_PERSONA.format(title=self.pack.title)
        if self.pack.dm_identity:
            base += (
                f" Tonight you host in the person of {self.pack.dm_identity}"
                + (f" — {self.pack.dm_voice}." if self.pack.dm_voice else ".")
                + " Stay in that voice in everything you say."
            )
        if self.pack.premise:
            base += f" The premise of tonight's game: {self.pack.premise}"
        return base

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
            self._persona()
            + " Narrate the transition into the phase below, in second "
              "person, atmospheric but concise (under 120 words). Explain "
              "what the players should DO now, including any rules of the "
              "phase."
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
        """Deal the next undealt clue of the current evidence round, with a
        DM comment delivered as the card hits the table."""
        with self.lock:
            if self.phase != Phase.EVIDENCE:
                raise ValueError("Clues are only dealt during an evidence round.")
            for clue in self.round_clues():
                if clue["id"] not in self.dealt_clue_ids:
                    self.dealt_clue_ids.append(clue["id"])
                    comment = self._comment_on_clue(clue)
                    self.table_log.append({"speaker": "keeper", "text": comment})
                    return {"clue": {**clue, "comment": comment}, "state": self.state()}
            raise ValueError("All clues for this round have been dealt.")

    def _comment_on_clue(self, clue: dict) -> str:
        if clue["id"] in self.clue_comments:
            return self.clue_comments[clue["id"]]
        system = (
            self._persona()
            + " A new piece of evidence has just been dealt to the table. "
              "React to it in 1-2 sentences, in character, as a host "
              "commenting while the players read. If it looks damning but "
              "is a distraction, you may play it up; if it is truly "
              "decisive, you may stay conspicuously cool. Never explain what "
              "the clue PROVES — only color, atmosphere, and misdirection."
        )
        user = (
            f"NEW EVIDENCE — {clue['title']}: {clue['text']}\n\n"
            f"WHAT THE TABLE ALREADY KNOWS:\n{self._table_context()}\n\n"
            f"FULL TRUTH (calibration only — reveal NOTHING):\n{self._referee_context()}"
        )
        comment = llm.chat(system, user, max_tokens=200)
        # The audit baseline is the table's own knowledge INCLUDING this clue.
        checked, _ = leak_check.check_answer(
            comment, self.pack,
            self._table_context() + f"\n\n{clue['title']}: {clue['text']}",
        )
        self.clue_comments[clue["id"]] = checked
        return checked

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

    # ---- table talk (public channel) ---------------------------------------

    def _require_table_talk_phase(self):
        if self.phase not in TABLE_TALK_PHASES:
            raise ValueError(
                "Keeper only takes table questions during introductions, "
                "evidence and discussion."
            )

    def table_ask(self, question: str) -> dict:
        """A question asked out loud — the answer is heard by the whole table,
        so the retrieval scope is public material plus dealt clues only.
        No character booklets ever enter this channel."""
        with self.lock:
            self._require_table_talk_phase()
            chunks = rag.retrieve(self.pack, None, question)
            context = rag.format_context(chunks)
            dealt = [
                c for c in self.pack.clues if c["id"] in self.dealt_clue_ids
            ]
            if dealt:
                context += "\n\n---\n\n## Evidence dealt so far\n" + "\n".join(
                    f"- {c['title']}: {c['text']}" for c in dealt
                )
            system = (
                self._persona()
                + " The whole table hears your answer, so speak only from "
                  "the source material below — never from any character's "
                  "private knowledge. Answer in your game-master voice, "
                  "under 120 words. If the material does not say, say so."
            )
            user = f"SOURCE MATERIAL:\n{context}\n\nTHE TABLE ASKS: {question}"
            answer = llm.chat(system, user)
            answer, leaked = leak_check.check_answer(answer, self.pack, context)
            self.table_log.append({"speaker": "table", "text": question})
            self.table_log.append({"speaker": "keeper", "text": answer})
            return {
                "answer": answer,
                "leak_blocked": leaked,
                "citations": sorted({c.source for c in chunks}),
                "state": self.state(),
            }

    def nudge(self) -> dict:
        """The table asks Keeper to weigh in. Keeper reads the truth to find
        the table's blind spot, but the nudge itself must stay derivable
        from what the table has already seen — guidance, never answers."""
        with self.lock:
            self._require_table_talk_phase()
            table_context = self._table_context()
            recent = "\n".join(
                f"{'Table' if e['speaker'] == 'table' else 'Keeper'}: {e['text']}"
                for e in self.table_log[-12:]
            ) or "(nothing said yet)"
            system = (
                self._persona()
                + " The table is stuck or drifting and has asked you to weigh "
                  "in. Give ONE nudge — a pointed question, or a theatrical "
                  "remark that redirects their attention. You may steer them "
                  "toward a dealt clue they are ignoring, or away from a "
                  "theory the evidence cannot support, but speak in "
                  "questions and atmosphere, never conclusions. Reference "
                  "ONLY clues already dealt and facts the table already "
                  "knows — never hint at evidence that has not been dealt "
                  "yet, even obliquely. Under 80 words."
            )
            user = (
                f"WHAT THE TABLE KNOWS:\n{table_context}\n\n"
                f"RECENT TABLE TALK:\n{recent}\n\n"
                f"FULL TRUTH (calibration only — reveal NOTHING):\n{self._referee_context()}"
            )
            text, leaked = "", False
            for attempt in range(2):
                prompt = user
                if attempt == 1:
                    prompt += (
                        "\n\nYour previous attempt was rejected for revealing "
                        "too much. Strictly limit yourself to clues already "
                        "dealt above; questions only, no new information."
                    )
                candidate = llm.chat(system, prompt, max_tokens=250)
                candidate, leaked = leak_check.check_answer(candidate, self.pack, table_context)
                if not leaked:
                    text = candidate
                    break
                text = candidate  # fallback refusal from check_answer
            self.table_log.append({"speaker": "keeper", "text": text})
            return {"nudge": text, "leak_blocked": leaked, "state": self.state()}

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
        dealt = []
        for c in self.pack.clues:
            if c["id"] in self.dealt_clue_ids:
                entry = dict(c)
                if c["id"] in self.clue_comments:
                    entry["comment"] = self.clue_comments[c["id"]]
                dealt.append(entry)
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
            "table_talk_open": self.phase in TABLE_TALK_PHASES,
            "table_log": self.table_log[-50:],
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
