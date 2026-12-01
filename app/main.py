"""Keeper — FastAPI server. One shared table session, JSON API + static console."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import engine, rag
from .script_loader import list_packs, load_pack

app = FastAPI(title="Keeper — AI Game Master")

STATIC_DIR = Path(__file__).resolve().parent / "static"


class StartRequest(BaseModel):
    script_id: str


class AskRequest(BaseModel):
    character_id: str
    question: str


class TableAskRequest(BaseModel):
    question: str


class VoteRequest(BaseModel):
    voter_id: str
    accused_id: str


@app.get("/api/scripts")
def api_scripts():
    return {"scripts": list_packs()}


@app.post("/api/session/start")
def api_start(req: StartRequest):
    try:
        pack = load_pack(req.script_id)
    except (FileNotFoundError, ValueError, KeyError) as e:
        raise HTTPException(404, f"Cannot load script '{req.script_id}': {e}")
    session = engine.start_session(pack)
    return {
        "state": session.state(),
        "script": {
            "id": pack.id,
            "title": pack.title,
            "tagline": pack.tagline,
            "characters": pack.characters,
            "reading_minutes": pack.reading_minutes,
        },
    }


@app.get("/api/state")
def api_state():
    try:
        return engine.get_session().state()
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/api/phase/next")
def api_next_phase():
    try:
        return engine.get_session().advance()
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/api/clue/deal")
def api_deal_clue():
    try:
        return engine.get_session().deal_next_clue()
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/api/evidence/next-round")
def api_next_round():
    try:
        return engine.get_session().next_evidence_round()
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.get("/api/booklet/{character_id}")
def api_booklet(character_id: str):
    try:
        session = engine.get_session()
    except ValueError as e:
        raise HTTPException(409, str(e))
    if character_id not in session.pack.character_ids():
        raise HTTPException(404, "Unknown character.")
    return {
        "character_id": character_id,
        "booklet": rag.booklet_for(session.pack, character_id),
    }


@app.post("/api/ask")
def api_ask(req: AskRequest):
    try:
        return engine.get_session().ask(req.character_id, req.question)
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/api/table/ask")
def api_table_ask(req: TableAskRequest):
    try:
        return engine.get_session().table_ask(req.question)
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/api/table/nudge")
def api_table_nudge():
    try:
        return engine.get_session().nudge()
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/api/vote")
def api_vote(req: VoteRequest):
    try:
        return engine.get_session().cast_vote(req.voter_id, req.accused_id)
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/api/reveal")
def api_reveal():
    try:
        return engine.get_session().generate_reveal()
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/api/session/reset")
def api_reset():
    engine.reset_session()
    return {"ok": True}


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
