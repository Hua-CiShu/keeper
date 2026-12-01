"""OpenAI-compatible chat client with a mock fallback for offline development."""

from . import config

_client = None


def _get_client():
    global _client
    if _client is None:
        from openai import OpenAI
        _client = OpenAI(api_key=config.LLM_API_KEY, base_url=config.LLM_BASE_URL)
    return _client


def chat(system: str, user: str, temperature: float = 0.7, max_tokens: int = 1200) -> str:
    if config.MOCK_LLM:
        return _mock(system, user)
    resp = _get_client().chat.completions.create(
        model=config.LLM_MODEL,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        temperature=temperature,
        max_tokens=max_tokens,
    )
    return (resp.choices[0].message.content or "").strip()


def _mock(system: str, user: str) -> str:
    head = system.strip().splitlines()[0] if system.strip() else "Keeper"
    return (
        f"[MOCK LLM — set LLM_API_KEY to get real answers]\n\n"
        f"({head[:80]})\n\n"
        f"You asked/sent:\n{user[:400]}"
    )
