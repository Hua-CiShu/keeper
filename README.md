# Keeper — AI Game Master (Single-Device Edition)

One laptop at the table, four players, zero human hosts. Keeper runs a full
Jubensha (script murder) night: narrating phases, dealing clue cards, answering
private questions without spoilers, and delivering the reveal after the vote.

## Architecture

```
app/
  config.py         env-based settings (LLM provider, flags)
  llm.py            OpenAI-compatible client + offline mock mode
  script_loader.py  script pack -> scope-tagged knowledge chunks
  rag.py            role-scoped retrieval (security boundary) + keyword ranking
  leak_check.py     pre-display spoiler check (guarded facts + LLM audit)
  engine.py         explicit game state machine + narration/vote/reveal
  main.py           FastAPI routes
  static/index.html the table console (plain HTML/JS)
scripts_pack/
  the_last_toast/   original 4-player demo mystery (~30 min)
```

The AI core (`rag` + `engine` + `leak_check`) is UI-agnostic, so the same
logic maps onto a Streamlit console or a Dify chatflow (phase routing +
metadata-filtered knowledge) later.

**Spoiler safety, two layers:** (1) every chunk is tagged `public` /
`character:<id>` / `referee` and filtered server-side before any prompt is
built — player Q&A can never retrieve referee content; (2) every generated
answer passes a leak check (guarded-fact scan + optional LLM audit) before
display.

## Run locally

```bash
cd keeper
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt python-dotenv
cp .env.example .env        # paste your API key into .env
uvicorn app.main:app --reload
```

Open http://localhost:8000, pick **The Last Toast**, and play.

No API key yet? It runs anyway in mock mode (canned responses) so you can
click through the full flow: `KEEPER_MOCK_LLM=1 uvicorn app.main:app`.

### Switching LLM providers (`.env`)

| Provider | `LLM_BASE_URL` | `LLM_MODEL` |
|---|---|---|
| DeepSeek (default) | `https://api.deepseek.com` | `deepseek-chat` |
| Moonshot/Kimi | `https://api.moonshot.cn/v1` | `moonshot-v1-32k` |
| OpenAI | `https://api.openai.com/v1` | `gpt-4o-mini` |

## Keeper Live (multiplayer)

`app/static/live.html` (served at `/live`) is the online edition: create or
join a room with a 6-letter code, pick a character (bound to your token at
join — booklets and private Q&A are enforced server-side, no honor system),
and play from your own phone or laptop. State syncs by 2-second polling;
the room creator is the host and drives phase advances and clue dealing.

Rooms live in memory like the single-device session, so a server restart
(or free-tier sleep) clears them — acceptable for a hosted demo night.
The Streamlit build (`streamlit_app.py`) remains a single-device console
and is not used for multiplayer.

## Deploy to Streamlit Community Cloud (free, no credit card)

The repo includes `streamlit_app.py` — a second console over the same AI core.

1. Go to https://share.streamlit.io and sign in with GitHub.
2. **Create app** → repo `Hua-CiShu/keeper`, branch `main`, file `streamlit_app.py`.
3. In **Advanced settings → Secrets**, add:
   ```toml
   LLM_API_KEY = "sk-your-key-here"
   ```
4. Deploy — your game is live at `https://<app-name>.streamlit.app`.

## Deploy to Hugging Face Spaces (free, no credit card)

1. Create a Hugging Face account → **New Space** → SDK: **Docker** (blank template), name it `keeper`, Public.
2. Push this repo to the Space's git remote:
   ```bash
   git remote add hf https://huggingface.co/spaces/<your-username>/keeper
   git push hf main        # username + access token (hf.co/settings/tokens, write role)
   ```
3. In the Space's **Settings → Variables and secrets**, add `LLM_API_KEY`
   (and optionally `LLM_BASE_URL`, `LLM_MODEL` — defaults are DeepSeek).
4. Your game is live at `https://<your-username>-keeper.hf.space`.

Free Spaces sleep after 48h of inactivity and wake on the next visit —
open the URL once before demo night to warm it up.

## Deploy to Render

1. Push this `keeper/` folder to a GitHub repo.
2. Render → New → Blueprint → pick the repo (uses `render.yaml`), or
   New → Web Service with:
   - Build: `pip install -r requirements.txt python-dotenv`
   - Start: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
3. Add env vars `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` in the dashboard.

Note: game state lives in memory (one table session at a time) — a restart
resets the game, which is acceptable for a hosted demo night.

## Game flow

Gathering → Reading (timed, private booth) → Introductions →
Evidence rounds ×2 (tap to deal clue cards) → Discussion →
Vote (private, honor system) → AI Reveal.

## Generate a script pack from a story

`tools/generate_pack.py` turns any raw story into a complete, playable
script pack — this is how the RAG knowledge base is formed:

```bash
python -m tools.generate_pack stories/the_alice_scandal/story_zh.md \
    --slug the_alice_scandal --title "谁是 Alice"
```

Five inspectable stages, all saved under `scripts_pack/<slug>/build_log/`:

1. **analysis** — playable cast vs NPCs, core mystery, culprit, timeline
2. **design** — per-character secrets/goals, clue chain (with red herrings),
   vote question, DM persona, guarded facts for the spoiler firewall
3. **artifacts** — `public/setting.md`, `referee/truth.md`, one private
   booklet per character (each generated knowing only its own knowledge —
   the same information isolation the game enforces), and `script.json`
4. **validation** — structural load, guarded-fact scan of innocent
   booklets, and an LLM solvability audit
5. **chunks** — the scope-tagged RAG chunk map (`05_chunks.json`): exactly
   what the DM's retrieval layer will serve, per scope

Optional pack metadata (see `the_last_toast` or a generated pack):
`vote_question`, `premise`, `dm_identity`/`dm_voice` (in-fiction host
persona), `guarded_facts`.

> **Players:** never read `referee/` or `build_log/` — they contain the truth.

## Writing your own script pack by hand

Copy `scripts_pack/the_last_toast/` and edit:

- `script.json` — characters, clues (with round numbers), `murderer`,
  `guarded_facts` (phrases the leak checker must never let through)
- `public/*.md` — known to everyone
- `characters/<id>.md` — private booklet for that character
- `referee/*.md` — the full truth; never served to players

Demo content is fictional; any resemblance to real persons is for
classroom satire only.
