"""Keeper — FastAPI server. One shared table session, JSON API + static console."""

from __future__ import annotations

from typing import Optional

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import engine, packgen, rag, rooms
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
        "script": _script_meta(pack),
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


@app.get("/live")
def live():
    return FileResponse(STATIC_DIR / "live.html")


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# ================= Keeper Live (multiplayer rooms) ==========================

class CreateRoomRequest(BaseModel):
    script_id: str
    name: str
    character_id: str


class JoinRoomRequest(BaseModel):
    name: str
    character_id: str


class RoomAskRequest(BaseModel):
    question: str
    token: str


class RoomVoteRequest(BaseModel):
    accused_id: str
    token: str


def _err(e: ValueError) -> HTTPException:
    msg = str(e)
    if "not found" in msg:
        return HTTPException(404, msg)
    if "token" in msg or "host" in msg:
        return HTTPException(403, msg)
    return HTTPException(409, msg)


def _script_meta(pack) -> dict:
    return {
        "id": pack.id,
        "title": pack.title,
        "tagline": pack.tagline,
        "characters": pack.characters,
        "reading_minutes": pack.reading_minutes,
        "vote_question": pack.vote_question,
        "premise": pack.premise,
    }


def _room_state(room: rooms.Room, player: dict) -> dict:
    state = room.game.state()
    state["you"] = {
        "name": player["name"],
        "character_id": player["character_id"],
        "is_host": player["is_host"],
        "has_voted": player["character_id"] in room.game.votes,
    }
    state["players"] = room.public_players()
    state["room_code"] = room.code
    state["script"] = _script_meta(room.pack)
    return state


@app.get("/api/scripts/{script_id}")
def api_script_meta(script_id: str):
    try:
        return _script_meta(load_pack(script_id))
    except (FileNotFoundError, ValueError, KeyError) as e:
        raise HTTPException(404, f"Cannot load script '{script_id}': {e}")


@app.post("/api/rooms")
def api_create_room(req: CreateRoomRequest):
    try:
        room, player = rooms.create_room(req.script_id, req.name, req.character_id)
    except (ValueError, FileNotFoundError, KeyError) as e:
        raise _err(ValueError(str(e)))
    return {"code": room.code, "token": player["token"], "state": _room_state(room, player)}


@app.get("/api/rooms/{code}/info")
def api_room_info(code: str):
    try:
        room = rooms.get_room(code)
    except ValueError as e:
        raise _err(e)
    return {
        "code": room.code,
        "script": _script_meta(room.pack),
        "players": room.public_players(),
        "capacity": len(room.pack.characters),
    }


@app.post("/api/rooms/{code}/join")
def api_join_room(code: str, req: JoinRoomRequest):
    try:
        room, player = rooms.join_room(code, req.name, req.character_id)
    except ValueError as e:
        raise _err(e)
    return {"code": room.code, "token": player["token"], "state": _room_state(room, player)}


def _auth_room(code: str, token: str | None) -> tuple[rooms.Room, dict]:
    try:
        room = rooms.get_room(code)
        player = rooms.auth(room, token)
    except ValueError as e:
        raise _err(e)
    return room, player


@app.get("/api/rooms/{code}/state")
def api_room_state(code: str, token: Optional[str] = None):
    room, player = _auth_room(code, token)
    return _room_state(room, player)


@app.post("/api/rooms/{code}/phase")
def api_room_phase(code: str, token: str):
    room, player = _auth_room(code, token)
    try:
        rooms.require_host(player)
        room.game.advance()
    except ValueError as e:
        raise _err(e)
    return _room_state(room, player)


@app.post("/api/rooms/{code}/clue/deal")
def api_room_deal(code: str, token: str):
    room, player = _auth_room(code, token)
    try:
        rooms.require_host(player)
        result = room.game.deal_next_clue()
    except ValueError as e:
        raise _err(e)
    return {"clue": result["clue"], "state": _room_state(room, player)}


@app.post("/api/rooms/{code}/evidence/next-round")
def api_room_next_round(code: str, token: str):
    room, player = _auth_room(code, token)
    try:
        rooms.require_host(player)
        room.game.next_evidence_round()
    except ValueError as e:
        raise _err(e)
    return _room_state(room, player)


@app.get("/api/rooms/{code}/booklet")
def api_room_booklet(code: str, token: Optional[str] = None):
    room, player = _auth_room(code, token)
    return {
        "character_id": player["character_id"],
        "booklet": rag.booklet_for(room.pack, player["character_id"]),
    }


@app.post("/api/rooms/{code}/ask")
def api_room_ask(code: str, req: RoomAskRequest):
    room, player = _auth_room(code, req.token)
    try:
        return room.game.ask(player["character_id"], req.question)
    except ValueError as e:
        raise _err(e)


@app.post("/api/rooms/{code}/table/ask")
def api_room_table_ask(code: str, req: RoomAskRequest):
    room, player = _auth_room(code, req.token)
    try:
        room.game.table_ask(req.question)
    except ValueError as e:
        raise _err(e)
    return _room_state(room, player)


@app.post("/api/rooms/{code}/table/nudge")
def api_room_nudge(code: str, token: str):
    room, player = _auth_room(code, token)
    try:
        room.game.nudge()
    except ValueError as e:
        raise _err(e)
    return _room_state(room, player)


@app.post("/api/rooms/{code}/vote")
def api_room_vote(code: str, req: RoomVoteRequest):
    room, player = _auth_room(code, req.token)
    try:
        room.game.cast_vote(player["character_id"], req.accused_id)
    except ValueError as e:
        raise _err(e)
    return _room_state(room, player)


@app.post("/api/rooms/{code}/reveal")
def api_room_reveal(code: str, token: str):
    room, player = _auth_room(code, token)
    try:
        result = room.game.generate_reveal()
    except ValueError as e:
        raise _err(e)
    return {"reveal": result["reveal"], "state": _room_state(room, player)}


@app.post("/api/rooms/{code}/reset")
def api_room_reset(code: str, token: str):
    room, player = _auth_room(code, token)
    try:
        rooms.require_host(player)
    except ValueError as e:
        raise _err(e)
    rooms.destroy_room(code)
    return {"ok": True}


# ================= Story-to-pack generation ================================

import threading
import time
import uuid

_gen_jobs: dict = {}


class GenerateRequest(BaseModel):
    title: str
    story: str


@app.post("/api/generate")
def api_generate(req: GenerateRequest):
    title = req.title.strip()
    story = req.story.strip()
    if not title:
        raise HTTPException(400, "Title is required.")
    if len(story) < 200:
        raise HTTPException(400, "Story is too short to build a mystery from (200+ chars).")
    job_id = uuid.uuid4().hex[:12]
    slug = f"gen_{int(time.time())}"
    job = {"status": "running", "log": [], "slug": slug, "title": title,
           "ok": None, "error": None}
    _gen_jobs[job_id] = job

    def work():
        try:
            result = packgen.generate_pack(
                story=story, slug=slug, title=title,
                progress=lambda m: job["log"].append(m),
            )
            job["ok"] = result["ok"]
            job["status"] = "done"
        except Exception as e:  # surfaced to the UI verbatim
            job["error"] = str(e)
            job["status"] = "error"

    threading.Thread(target=work, daemon=True).start()
    return {"job_id": job_id}


@app.get("/api/generate/{job_id}")
def api_generate_status(job_id: str):
    job = _gen_jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "Unknown job.")
    return job
