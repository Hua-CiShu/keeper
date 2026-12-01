import os

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


def _flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com")
LLM_MODEL = os.environ.get("LLM_MODEL", "deepseek-chat")

MOCK_LLM = _flag("KEEPER_MOCK_LLM", default=False) or not LLM_API_KEY
LLM_LEAK_CHECK = _flag("KEEPER_LLM_LEAK_CHECK", default=True)

# Rough char budget for scoped context stuffed into one prompt.
MAX_CONTEXT_CHARS = 24000
