"""Unlock with Touch ID, falling back to an app password (hashed, in Keychain)."""
from __future__ import annotations

import getpass
import hashlib
import hmac
import os
import sys
import threading
import time

from . import secrets

PW_KEY = "unlock_password_hash"


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)


def make_hash(password: str) -> str:
    salt = os.urandom(16)
    return salt.hex() + ":" + _hash(password, salt).hex()


def verify_hash(password: str, stored: str) -> bool:
    try:
        salt_hex, h_hex = stored.split(":")
    except ValueError:
        return False
    return hmac.compare_digest(_hash(password, bytes.fromhex(salt_hex)).hex(), h_hex)


def has_password() -> bool:
    return secrets.get_secret(PW_KEY) is not None


def set_password() -> None:
    while True:
        p1 = getpass.getpass("Choose an unlock password (8+ characters): ")
        if len(p1) < 8:
            print("Too short, try again.")
            continue
        if getpass.getpass("Type it again: ") != p1:
            print("Those didn't match, try again.")
            continue
        secrets.set_secret(PW_KEY, make_hash(p1))
        print("Password saved to your Keychain.")
        return


def check_password(password: str) -> bool:
    stored = secrets.get_secret(PW_KEY)
    return bool(stored) and verify_hash(password, stored)


def touch_id(reason: str) -> bool | None:
    """True = success, False = failed/cancelled, None = Touch ID unavailable."""
    if sys.platform != "darwin":
        return None
    try:
        from LocalAuthentication import (
            LAContext,
            LAPolicyDeviceOwnerAuthenticationWithBiometrics,
        )
    except ImportError:
        return None
    ctx = LAContext.alloc().init()
    policy = LAPolicyDeviceOwnerAuthenticationWithBiometrics
    can, _err = ctx.canEvaluatePolicy_error_(policy, None)
    if not can:
        return None
    done = threading.Event()
    result = {"ok": False}

    def reply(success, _error):
        result["ok"] = bool(success)
        done.set()

    ctx.evaluatePolicy_localizedReason_reply_(policy, reason, reply)
    done.wait(90)
    return result["ok"]


def unlock(cfg: dict, name: str = "Aria") -> bool:
    sec = cfg["security"]
    if not sec.get("require_unlock", True):
        return True
    if not has_password():
        print("First run: set an unlock password (used whenever Touch ID isn't available).")
        set_password()
    if sec.get("use_touch_id", True):
        print("👆 Touch ID to unlock…")
        r = touch_id(f"unlock {name}")
        if r:
            return True
        print("Touch ID isn't available here — using your password." if r is None
              else "Touch ID didn't go through — use your password instead.")
    for attempt in range(3):
        if check_password(getpass.getpass("Password: ")):
            return True
        print("Wrong password.")
        time.sleep(1.5 * (attempt + 1))
    return False
