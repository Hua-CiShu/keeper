"""CLI wrapper for app.packgen — generate a script pack from a story file.

Usage:
    python -m tools.generate_pack stories/the_alice_scandal/story_zh.md \
        --slug the_alice_scandal --title "谁是 Alice"
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.packgen import generate_pack  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate a jubensha script pack from a story file.")
    ap.add_argument("story", help="path to the raw story markdown")
    ap.add_argument("--slug", required=True, help="pack id / folder name (ascii)")
    ap.add_argument("--title", required=True, help="pack display title")
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--clues-per-round", type=int, default=3)
    ap.add_argument("--reading-minutes", type=int, default=8)
    args = ap.parse_args()

    story = Path(args.story).read_text(encoding="utf-8")
    result = generate_pack(
        story=story,
        slug=args.slug,
        title=args.title,
        rounds=args.rounds,
        clues_per_round=args.clues_per_round,
        reading_minutes=args.reading_minutes,
        progress=lambda msg: print(f"  {msg}"),
    )
    print(f"\nDone: {result['pack_dir']}" + ("" if result["ok"] else " (WITH WARNINGS)"))
    print("Load it in the app and play. Players must NOT read build_log/ or referee/.")


if __name__ == "__main__":
    main()
