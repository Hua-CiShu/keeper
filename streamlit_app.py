"""Keeper — Streamlit table console.

A second UI over the same AI core (engine/rag/leak_check/llm) used by the
FastAPI build. Deployable free on Streamlit Community Cloud.
"""

import os

import streamlit as st

# Bridge Streamlit Cloud secrets -> env vars consumed by app.config
for _k, _v in st.secrets.items():
    os.environ.setdefault(_k, str(_v))

from app import engine, rag  # noqa: E402
from app.script_loader import list_packs, load_pack  # noqa: E402

st.set_page_config(page_title="Keeper — AI Game Master", page_icon="🕯️")

PHASE_HINTS = {
    "lobby": "Welcome. When everyone is seated, advance to begin the night.",
    "reading": "Each player: open the Private Booth, read your booklet alone, then clear it. Honor system.",
    "introductions": "Go around the table. Each player introduces their character — name, role, and their relationship to Julian.",
    "evidence": "Tap 'Deal Clue Card' to reveal evidence one card at a time. Discuss after each card.",
    "discussion": "Open discussion. Accuse, defend, bluff. When the table is ready, call the vote.",
    "vote": "Vote privately, one at a time: pick your own character, name your suspect, lock it in.",
    "reveal": "The moment of truth.",
}


def new_game(script_id: str):
    st.session_state.session = engine.GameSession(load_pack(script_id))
    st.session_state.booth_char = None
    st.session_state.chat = []


def booth_clear():
    st.session_state.booth_char = None
    st.session_state.chat = []


# ---------------------------------------------------------------- landing
if "session" not in st.session_state or st.session_state.session is None:
    st.title("🕯️ KEEPER")
    st.caption("An AI game master for your murder-mystery night. Four friends, one laptop, zero hosts.")
    for s in list_packs():
        with st.container(border=True):
            st.subheader(s["title"])
            st.write(f"*{s['tagline']}*")
            st.caption(f"{s['player_count']} players · AI-hosted")
            if st.button("Begin this mystery", key=s["id"], type="primary"):
                new_game(s["id"])
                st.rerun()
    st.stop()

game: engine.GameSession = st.session_state.session
pack = game.pack
state = game.state()

# ---------------------------------------------------------------- header
st.title(f"🕯️ {pack.title}")
cols = st.columns([3, 2, 2, 2])
cols[0].markdown(f"**Phase:** {state['phase_title']}"
                 + (f" · Round {state['evidence_round']}/{state['evidence_rounds']}"
                    if state["phase"] == "evidence" else ""))
if cols[1].button("Next Phase →", type="primary", disabled=state["phase"] == "reveal"):
    with st.spinner("Keeper sets the scene…"):
        game.advance()
    st.rerun()
if cols[2].button("🎭 Private Booth"):
    st.session_state.booth_open = not st.session_state.get("booth_open", False)
if cols[3].button("Reset"):
    st.session_state.session = None
    st.rerun()

if state["narration"]:
    st.info(state["narration"])
st.caption(PHASE_HINTS[state["phase"]])
st.divider()

# ---------------------------------------------------------------- private booth
if st.session_state.get("booth_open"):
    with st.container(border=True):
        st.subheader("🎭 Private Booth")
        st.caption("Everyone else: look away. Everything shown here is filtered to what YOUR character may know.")
        if st.session_state.booth_char is None:
            pick = st.columns(len(pack.characters))
            for col, c in zip(pick, pack.characters):
                if col.button(f"{c['name']}\n\n*{c['role']}*", key=f"booth-{c['id']}", use_container_width=True):
                    st.session_state.booth_char = c["id"]
                    st.session_state.chat = []
                    st.rerun()
        else:
            cid = st.session_state.booth_char
            c = next(x for x in pack.characters if x["id"] == cid)
            st.markdown(f"### {c['name']} — *{c['role']}*")
            tab_book, tab_ask = st.tabs(["📖 My Booklet", "🕯️ Ask Keeper"])
            with tab_book:
                st.markdown(rag.booklet_for(pack, cid))
            with tab_ask:
                for qa in st.session_state.chat:
                    st.markdown(f"**You:** {qa['q']}")
                    st.markdown(f"🕯️ {qa['a']}")
                    st.caption(f"sources: {', '.join(qa['src'])}")
                q = st.text_input("Ask about the setting, the timeline, what you saw…", key="ask-box")
                if st.button("Ask", type="primary") and q.strip():
                    with st.spinner("Keeper ponders…"):
                        r = game.ask(cid, q.strip())
                    st.session_state.chat.append({"q": q, "a": r["answer"], "src": r["citations"]})
                    st.rerun()
            if st.button("🧹 Clear Screen & Step Away", type="secondary"):
                booth_clear()
                st.session_state.booth_open = False
                st.rerun()
    st.divider()

# ---------------------------------------------------------------- phase content
if state["phase"] == "reading":
    st.markdown(f"## ⏳ {state['reading_minutes']} minutes")
    st.write("Read your booklet in the Private Booth. When the time is up, advance to introductions.")

elif state["phase"] == "evidence":
    left = state["clues_remaining_this_round"]
    c1, c2 = st.columns(2)
    if c1.button(f"🂠 Deal Clue Card ({left} left)", type="primary", disabled=left == 0):
        game.deal_next_clue()
        st.rerun()
    if c2.button("Begin Next Round →",
                 disabled=not (left == 0 and state["evidence_round"] < state["evidence_rounds"])):
        with st.spinner("Keeper sets the scene…"):
            game.next_evidence_round()
        st.rerun()
    for clue in reversed(state["dealt_clues"]):
        with st.container(border=True):
            st.markdown(f"**🂠 {clue['title']}** · *round {clue['round']}*")
            st.write(clue["text"])
            if clue.get("comment"):
                st.caption(f"🕯️ Keeper: *{clue['comment']}*")

elif state["phase"] == "vote":
    st.write(f"Votes cast: **{state['votes_cast']}/{state['player_count']}**")
    names = {c["id"]: f"{c['name']} — {c['role']}" for c in pack.characters}
    voter = st.selectbox("I am…", options=list(names), format_func=names.get)
    accused = st.selectbox("I accuse…", options=list(names), format_func=names.get)
    if st.button("Lock in my vote", type="primary"):
        try:
            game.cast_vote(voter, accused)
        except ValueError as e:
            st.error(str(e))
        st.rerun()
    if state["votes_cast"] >= state["player_count"]:
        st.success("All votes are in. Advance to the reveal.")

elif state["phase"] == "reveal":
    if game.reveal_text:
        st.markdown(game.reveal_text)
    elif st.button("🔥 Reveal the Truth", type="primary"):
        with st.spinner("Consulting the truth…"):
            game.generate_reveal()
        st.rerun()

# ---------------------------------------------------------------- table talk
if state["table_talk_open"]:
    st.divider()
    st.subheader("🗣️ Table Talk — Keeper is listening")
    st.caption("Ask Keeper out loud — everyone hears the answer, so Keeper speaks "
               "only of what the whole table may know. Stuck? Ask Keeper to weigh in.")
    for entry in game.table_log[-50:]:
        if entry["speaker"] == "table":
            st.markdown(f"**Table:** {entry['text']}")
        else:
            st.markdown(f"🕯️ *{entry['text']}*")
    q = st.text_input("The table asks…", key="table-ask-box")
    c1, c2 = st.columns(2)
    if c1.button("Ask Keeper", type="primary") and q.strip():
        with st.spinner("Keeper considers…"):
            game.table_ask(q.strip())
        st.rerun()
    if c2.button("🎲 Keeper, weigh in"):
        with st.spinner("Keeper thinks…"):
            game.nudge()
        st.rerun()

elif state["phase"] in ("lobby", "introductions", "discussion"):
    st.write("Follow the narration above. Advance when the table is ready.")
