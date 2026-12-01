"""Room registry for Keeper Live (multiplayer).

A Room binds one GameSession to a set of players. Identity is bound at
join time: each player holds a token that maps to exactly one character,
so private booklets and private Q&A are enforced server-side instead of
by the table's honor system. Rooms live in memory like the single-device
session registry; stale rooms are swept lazily.
"""

from __future__ import annotations

import secrets
import string
import threading
import time
import uuid

from .engine import GameSession
from .script_loader import ScriptPack, load_pack

ROOM_TTL_SECONDS = 6 * 3600

_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no easily-confused chars


class Room:
    def __init__(self, code: str, script_id: str):
        self.code = code
        self.game = GameSession(load_pack(script_id))
        self.players: list[dict] = []
        self.created_at = time.time()
        self.lock = threading.Lock()

    @property
    def pack(self) -> ScriptPack:
        return self.game.pack

    def character_free(self, character_id: str) -> bool:
        return all(p["character_id"] != character_id for p in self.players)

    def add_player(self, name: str, character_id: str, is_host: bool) -> dict:
        ids = self.pack.character_ids()
        if character_id not in ids:
            raise ValueError("Unknown character.")
        if not self.character_free(character_id):
            raise ValueError("That character is already taken in this room.")
        if len(self.players) >= len(ids):
            raise ValueError("This room is full.")
        if not name.strip():
            raise ValueError("Name is required.")
        player = {
            "id": uuid.uuid4().hex,
            "name": name.strip()[:24],
            "character_id": character_id,
            "token": secrets.token_urlsafe(16),
            "is_host": is_host,
        }
        self.players.append(player)
        return player

    def public_players(self) -> list[dict]:
        return [
            {
                "name": p["name"],
                "character_id": p["character_id"],
                "character_name": self.game.character_name(p["character_id"]),
                "is_host": p["is_host"],
            }
            for p in self.players
        ]


_rooms: dict[str, Room] = {}
_rooms_lock = threading.Lock()


def _sweep():
    cutoff = time.time() - ROOM_TTL_SECONDS
    for code in [c for c, r in _rooms.items() if r.created_at < cutoff]:
        del _rooms[code]


def _new_code() -> str:
    while True:
        code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(6))
        if code not in _rooms:
            return code


def create_room(script_id: str, name: str, character_id: str) -> tuple[Room, dict]:
    with _rooms_lock:
        _sweep()
        room = Room(_new_code(), script_id)  # validates script + character ids
        player = room.add_player(name, character_id, is_host=True)
        _rooms[room.code] = room
        return room, player


def get_room(code: str) -> Room:
    with _rooms_lock:
        _sweep()
        room = _rooms.get((code or "").upper())
    if room is None:
        raise ValueError("Room not found. Check the code — or it may have expired.")
    return room


def join_room(code: str, name: str, character_id: str) -> tuple[Room, dict]:
    room = get_room(code)
    with room.lock:
        player = room.add_player(name, character_id, is_host=False)
    return room, player


def auth(room: Room, token: str | None) -> dict:
    for p in room.players:
        if token and p["token"] == token:
            return p
    raise ValueError("Invalid or missing token. Rejoin the room.")


def require_host(player: dict) -> None:
    if not player["is_host"]:
        raise ValueError("Only the room host can do that.")


def destroy_room(code: str) -> None:
    with _rooms_lock:
        _rooms.pop(code.upper(), None)
