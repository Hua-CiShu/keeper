"""Generate a complete jubensha script pack from a raw story file.

Pipeline (each stage saves its artifact under scripts_pack/<slug>/build_log/
so the RAG knowledge-base formation is fully inspectable):

  1. analysis   — characters (playable vs NPC), mystery, culprit, timeline
  2. design     — roles, secrets, clue chain, vote question, guarded facts
  3. artifacts  — public setting, referee truth, per-character booklets,
                  script.json  (the actual RAG source documents)
  4. validation — structural load + guarded-fact scan + LLM solvability audit
  5. chunks     — the scope-tagged RAG chunk map, exported for inspection

Usage:
    python -m tools.generate_pack stories/the_alice_scandal/story_zh.md \
        --slug the_alice_scandal --title "谁是 Alice"
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import llm  # noqa: E402
from app.leak_check import _normalize  # noqa: E402
from app.script_loader import load_pack  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PACKS = ROOT / "scripts_pack"


def banner(stage: str, text: str) -> None:
    print(f"\n{'=' * 64}\n[Stage {stage}] {text}\n{'=' * 64}")


def ask_json(system: str, user: str, max_tokens: int = 3000) -> dict:
    """LLM call that must return a JSON object; fences tolerated."""
    raw = llm.chat(system, user, temperature=0.5, max_tokens=max_tokens)
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.M)
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise ValueError(f"Model did not return JSON:\n{raw[:500]}")
    return json.loads(match.group(0))


def save(log_dir: Path, name: str, content) -> None:
    path = log_dir / name
    if isinstance(content, (dict, list)):
        path.write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        path.write_text(str(content), encoding="utf-8")
    print(f"  -> saved build_log/{name}")


# ------------------------------------------------------------------ stages

def stage_analysis(story: str, log: Path) -> dict:
    banner(1, "Analysis — extracting cast, mystery and timeline")
    system = (
        "You are a professional jubensha (script murder) scriptwriter's analyst. "
        "Read the raw story and output ONE JSON object with keys: "
        "playable_characters (array of {id, name, role, public_blurb}; id = lowercase "
        "ascii slug like 'alice_green'; public_blurb = one sentence of table-public "
        "flavor, spoiler-free), npcs (array of {name, role}), core_mystery (one "
        "sentence: what the players must find out), culprit_id (id of the playable "
        "character who IS the answer), timeline (array of dated events). "
        "Keep the story's own names and language."
    )
    result = ask_json(system, f"RAW STORY:\n{story}")
    save(log, "01_analysis.json", result)
    print(f"  playable: {[c['id'] for c in result['playable_characters']]}")
    print(f"  culprit : {result['culprit_id']}")
    print(f"  mystery : {result['core_mystery']}")
    return result


def stage_design(story: str, analysis: dict, args, log: Path) -> dict:
    banner(2, "Design — roles, secrets, clue chain, guarded facts")
    n_clues = args.rounds * args.clues_per_round
    system = (
        "You are a professional jubensha designer. Using the story and analysis, "
        "design the full game and output ONE JSON object with keys:\n"
        "characters: array, one per playable character, of {id, name, role, "
        "public_blurb, secrets (what only they know), goals (2-4 in-game goals)};\n"
        f"clues: exactly {n_clues} items of {{id ('c1'..), round (1..{args.rounds}), "
        "title, text (self-contained evidence statement the table reads), purpose "
        "(what it proves), red_herring (true/false)}} — the decisive chain must "
        "let attentive players deduce the culprit, with at least 2 red herrings;\n"
        "vote_question: the question players vote on (story language);\n"
        "premise: 1-2 sentences describing tonight's setup for the host AI;\n"
        "dm_identity, dm_voice: the in-fiction host persona (from the story; "
        "empty strings if none);\n"
        "guarded_facts: 6-10 short phrases that would DIRECTLY reveal the culprit "
        "or core mechanism (story language) — used by the spoiler firewall.\n"
        "Keep the story's own names and language."
    )
    result = ask_json(system, f"RAW STORY:\n{story}\n\nANALYSIS:\n{json.dumps(analysis, ensure_ascii=False)}")
    save(log, "02_design.json", result)
    herrings = [c['title'] for c in result['clues'] if c.get('red_herring')]
    print(f"  clues   : {len(result['clues'])} (red herrings: {herrings})")
    print(f"  vote    : {result['vote_question']}")
    print(f"  guarded : {len(result['guarded_facts'])} phrases")
    return result


def stage_artifacts(story: str, analysis: dict, design: dict, args, pack_dir: Path, log: Path) -> None:
    banner(3, "Artifacts — setting, truth, booklets, script.json")
    ctx = (
        f"RAW STORY:\n{story}\n\nDESIGN:\n{json.dumps(design, ensure_ascii=False)}\n\n"
        f"CORE MYSTERY: {analysis['core_mystery']}\nCULPRIT: {design_culprit(design)}"
    )

    print("  generating public/setting.md ...")
    setting = llm.chat(
        "Write the PUBLIC setting document of a jubensha script pack, in the "
        "story's language, markdown with '## ' section headings: the occasion, "
        "what everyone publicly knows, how the evening will run (reading, "
        "introductions, evidence rounds, discussion, vote, reveal). Never hint "
        "at the solution. Atmospheric but precise.",
        ctx, max_tokens=1500,
    )
    (pack_dir / "public").mkdir(parents=True, exist_ok=True)
    (pack_dir / "public" / "setting.md").write_text(setting, encoding="utf-8")

    print("  generating referee/truth.md ...")
    truth = llm.chat(
        "Write the REFEREE-ONLY truth document of a jubensha script pack, in the "
        "story's language, markdown with '## ' section headings: what actually "
        "happened (full solution), the core mechanism/trick, the complete "
        "timeline, each character's true situation, which clues are decisive and "
        "which are red herrings, and guidance for the final reveal. This is for "
        "the host AI only and must state everything explicitly.",
        ctx, max_tokens=2500,
    )
    (pack_dir / "referee").mkdir(parents=True, exist_ok=True)
    (pack_dir / "referee" / "truth.md").write_text(truth, encoding="utf-8")

    (pack_dir / "characters").mkdir(parents=True, exist_ok=True)
    for ch in design["characters"]:
        print(f"  generating characters/{ch['id']}.md ...")
        is_culprit = ch["id"] == design_culprit(design)
        booklet = llm.chat(
            f"Write the PRIVATE booklet for one jubensha player character, in the "
            f"story's language, markdown with '## ' headings: who you are, your "
            f"version of events, your secrets, your goals. Character: "
            f"{json.dumps(ch, ensure_ascii=False)}.\n"
            + (
                "This character IS the hidden culprit. Tell them plainly, give "
                "them their cover story, and coach them to deflect without "
                "overacting. Never mention other characters' secrets."
                if is_culprit else
                "This character is NOT the culprit. Never reveal or hint at who "
                "the culprit is or any fact this character could not know. Give "
                "them honest knowledge, personal stakes, and reasons they might "
                "look suspicious anyway."
            ),
            ctx, max_tokens=1500,
        )
        (pack_dir / "characters" / f"{ch['id']}.md").write_text(booklet, encoding="utf-8")

    script_json = {
        "title": args.title,
        "tagline": analysis["core_mystery"],
        "reading_minutes": args.reading_minutes,
        "evidence_rounds": args.rounds,
        "murderer": design_culprit(design),
        "vote_question": design["vote_question"],
        "premise": design["premise"],
        "dm_identity": design.get("dm_identity", ""),
        "dm_voice": design.get("dm_voice", ""),
        "guarded_facts": design["guarded_facts"],
        "characters": [
            {"id": c["id"], "name": c["name"], "role": c["role"],
             "public_blurb": c["public_blurb"]}
            for c in design["characters"]
        ],
        "clues": [
            {"id": c["id"], "round": c["round"], "title": c["title"], "text": c["text"]}
            for c in design["clues"]
        ],
    }
    (pack_dir / "script.json").write_text(
        json.dumps(script_json, ensure_ascii=False, indent=2), encoding="utf-8")
    print("  -> script.json assembled")


def design_culprit(design: dict) -> str:
    for c in design["characters"]:
        if c.get("is_culprit"):
            return c["id"]
    return design.get("culprit_id", "")


def stage_validation(pack_dir: Path, slug: str, log: Path) -> bool:
    banner(4, "Validation — structure, spoiler scan, solvability audit")
    report = []

    pack = load_pack(slug)
    report.append(f"PASS structural load: {len(pack.chunks)} chunks, "
                  f"characters={pack.character_ids()}, murderer={pack.murderer}")
    print(f"  structure ok: {len(pack.chunks)} chunks")

    hits = []
    for ch in pack.characters:
        if ch["id"] == pack.murderer:
            continue
        text = _normalize((pack_dir / "characters" / f"{ch['id']}.md").read_text(encoding="utf-8"))
        for fact in pack.guarded_facts:
            if _normalize(fact) in text:
                hits.append(f"{ch['id']}.md contains guarded fact: {fact!r}")
    report.append(("FAIL " if hits else "PASS ") + "guarded-fact scan of innocent booklets")
    report += ["  " + h for h in hits]
    print("  guarded-fact scan:", "FAIL" if hits else "clean")

    booklets = "\n\n".join(
        (pack_dir / "characters" / f"{c['id']}.md").read_text(encoding="utf-8")
        for c in pack.characters if c["id"] != pack.murderer
    )
    clues = "\n".join(f"- {c['title']}: {c['text']}" for c in pack.clues)
    audit = llm.chat(
        "You are auditing a jubensha script pack for solvability and safety. "
        "Given the public clues and the innocent characters' booklets, answer: "
        "(1) Can an attentive player deduce the culprit from the clues alone? "
        "(2) Is any innocent booklet accidentally revealing the answer? "
        "(3) One-line verdict: SOLVABLE / NEEDS FIX, then reasons.",
        f"CLUES:\n{clues}\n\nINNOCENT BOOKLETS:\n{booklets}",
        temperature=0.0, max_tokens=600,
    )
    report.append("LLM audit:\n" + audit)
    print("  audit:", audit.strip().splitlines()[0] if audit.strip() else "(empty)")

    save(log, "04_validation.txt", "\n".join(report))
    return not hits


def stage_chunks(slug: str, log: Path) -> None:
    banner(5, "RAG chunks — the knowledge base the DM actually sees")
    pack = load_pack(slug)
    chunk_map = [
        {"id": c.id, "scope": c.scope, "source": c.source,
         "chars": len(c.text), "preview": c.text.strip().splitlines()[0][:60]}
        for c in pack.chunks
    ]
    save(log, "05_chunks.json", chunk_map)
    by_scope: dict[str, int] = {}
    for c in pack.chunks:
        by_scope[c.scope] = by_scope.get(c.scope, 0) + 1
    for scope, n in sorted(by_scope.items()):
        print(f"  {scope:24s} {n} chunks")


# ------------------------------------------------------------------ main

def main() -> None:
    ap = argparse.ArgumentParser(description="Generate a jubensha script pack from a story file.")
    ap.add_argument("story", help="path to the raw story markdown")
    ap.add_argument("--slug", required=True, help="pack id / folder name (ascii)")
    ap.add_argument("--title", required=True, help="pack display title")
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--clues-per-round", type=int, default=3)
    ap.add_argument("--reading-minutes", type=int, default=8)
    args = ap.parse_args()

    if not re.fullmatch(r"[a-z0-9_\-]+", args.slug):
        sys.exit("--slug must be lowercase ascii (letters, digits, _, -)")

    story = Path(args.story).read_text(encoding="utf-8")
    pack_dir = PACKS / args.slug
    log = pack_dir / "build_log"
    log.mkdir(parents=True, exist_ok=True)
    print(f"Story: {args.story} ({len(story)} chars) -> {pack_dir}")

    analysis = stage_analysis(story, log)
    design = stage_design(story, analysis, args, log)
    design["culprit_id"] = analysis["culprit_id"]
    stage_artifacts(story, analysis, design, args, pack_dir, log)
    ok = stage_validation(pack_dir, args.slug, log)
    stage_chunks(args.slug, log)

    banner("done", f"Pack '{args.slug}' generated" + ("" if ok else " — WITH WARNINGS, see build_log/04_validation.txt"))
    print(f"Load it in the app and play. Players must NOT read build_log/ or referee/.")


if __name__ == "__main__":
    main()
