"""Secrets (API keys, tokens, password hash) are stored in the macOS Keychain."""
from __future__ import annotations

import os

SERVICE = "aria-assistant"

ENV_FALLBACK = {
    "anthropic_api_key": "ANTHROPIC_API_KEY",
    "canvas_token": "CANVAS_TOKEN",
}


def get_secret(name: str) -> str | None:
    try:
        import keyring

        value = keyring.get_password(SERVICE, name)
        if value:
            return value
    except Exception:
        pass
    env = ENV_FALLBACK.get(name)
    return os.environ.get(env) if env else None


def set_secret(name: str, value: str) -> None:
    import keyring

    keyring.set_password(SERVICE, name, value)


def delete_secret(name: str) -> None:
    try:
        import keyring

        keyring.delete_password(SERVICE, name)
    except Exception:
        pass
