"""Configuration loading. User settings live in ~/.aria/config.yaml."""
from __future__ import annotations

import copy
import os
import shutil
from pathlib import Path

import yaml

ARIA_HOME = Path(os.environ.get("ARIA_HOME", Path.home() / ".aria")).expanduser()
CONFIG_PATH = ARIA_HOME / "config.yaml"
PROFILE_PATH = ARIA_HOME / "profile.yaml"
APPLICATIONS_LOG = ARIA_HOME / "applications.csv"
INDEX_DB = ARIA_HOME / "index.db"
TEMPLATES = Path(__file__).resolve().parent / "templates"

DEFAULTS: dict = {
    "assistant_name": "Mars",
    "your_name": "",
    "brain": {
        # auto   = local model for chat + documents, Claude for Chrome tasks
        # claude = Claude for everything
        # local  = Ollama for everything (fully offline except the websites you visit)
        "mode": "auto",
        "claude_model": "claude-sonnet-5-5",
        "local_model": "qwen2.5:7b",
        "embed_model": "nomic-embed-text",
        "ollama_host": "http://localhost:11434",
        "local_context": 16384,
        "local_vision_model": "",  # e.g. "qwen2.5vl:7b" for on-Mac screen help in local mode
    },
    "security": {
        "require_unlock": True,
        "use_touch_id": True,
        "lock_after_minutes": 15,
    },
    "documents": {
        "folders": ["~/Documents", "~/Desktop"],
        "extensions": [".pdf", ".docx", ".pptx", ".txt", ".md", ".csv"],
        "max_file_mb": 25,
        "exclude_dirs": ["node_modules", ".git", "Library", "__pycache__", ".venv", "venv"],
    },
    "notes_folder": "~/Documents/Mars Notes",
    "browser": {
        "chrome_profile_dir": "~/.aria/chrome-profile",
        "downloads_folder": "~/Downloads/Mars",
        "headless": False,
        "max_steps": 60,
        # Aria will never click submit/post/send-type buttons on these sites.
        "never_submit_on": ["canvas.sydney.edu.au"],
    },
    "canvas": {"base_url": "https://canvas.sydney.edu.au"},
    "email": {
        "default_account": "mail",  # for new emails: "mail" (Mail app / USyd) or "gmail"
        "mail_app": {"enabled": True, "accounts": []},  # [] = every account in Mail
        "gmail": {"enabled": True},
    },
    "ed": {"region": "au"},
    "routines": [],
    "mcp_servers": [],
    "gestures": {"enabled_on_start": False, "camera_index": 0, "mouse": True, "swipes": True,
                 "mouse_smoothing": 0.35},
    "voice": {
        "always_listening": True,   # hands-free: say "Mars, …" — no button
        "wake_word": "mars",
        "wake_variants": ["marz", "maars", "marss"],
        "follow_up_seconds": 8,
        "start_in_voice_mode": False,
        "stt_engine": "whisper",    # or "parakeet" (much faster on Apple Silicon: pip install parakeet-mlx)
        "tts_engine": "say",        # or "kokoro" (natural local voice: pip install kokoro-mlx)
        "kokoro_voice": "bf_emma",
        "whisper_model": "base.en",
        "tts_voice": "Karen",  # Australian English macOS voice
        "tts_rate": 190,
    },
}


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def ensure_home() -> None:
    ARIA_HOME.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(ARIA_HOME, 0o700)
    except OSError:
        pass
    for name, dest in (("config.yaml", CONFIG_PATH), ("profile.yaml", PROFILE_PATH)):
        if not dest.exists():
            shutil.copy(TEMPLATES / name, dest)


def load_config() -> dict:
    ensure_home()
    with open(CONFIG_PATH) as f:
        user = yaml.safe_load(f) or {}
    return _merge(DEFAULTS, user)


def load_profile_text() -> str:
    if PROFILE_PATH.exists():
        return PROFILE_PATH.read_text()
    return "(no profile set up yet — edit ~/.aria/profile.yaml)"


def load_profile() -> dict:
    try:
        return yaml.safe_load(load_profile_text()) or {}
    except yaml.YAMLError:
        return {}


def expand(p: str) -> Path:
    return Path(p).expanduser().resolve()
