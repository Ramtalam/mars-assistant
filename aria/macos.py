"""Control apps and windows on your Mac (used by voice commands and hand gestures)."""
from __future__ import annotations

import re
import subprocess

ARRANGE_SCRIPT = r'''
on run argv
  set mode to item 1 of argv
  tell application "Finder" to set b to bounds of window of desktop
  set sw to item 3 of b
  set sh to item 4 of b
  set top to 25
  if mode is "left" then
    set r to {0, top, sw / 2, sh - top}
  else if mode is "right" then
    set r to {sw / 2, top, sw / 2, sh - top}
  else if mode is "full" then
    set r to {0, top, sw, sh - top}
  else
    set r to {sw * 0.15, top + (sh - top) * 0.1, sw * 0.7, (sh - top) * 0.8}
  end if
  tell application "System Events"
    set p to first application process whose frontmost is true
    tell window 1 of p
      set position to {(item 1 of r) as integer, (item 2 of r) as integer}
      set size to {(item 3 of r) as integer, (item 4 of r) as integer}
    end tell
    return name of p
  end tell
end run
'''

QUIT_SCRIPT = 'on run argv\n tell application (item 1 of argv) to quit\nend run'
FOCUS_SCRIPT = 'on run argv\n tell application (item 1 of argv) to activate\nend run'
LIST_SCRIPT = ('tell application "System Events" to get name of every application process '
               'whose background only is false')
SAFE_NAME = re.compile(r"^[\w .&'+\-()]{1,60}$")


class MacError(RuntimeError):
    pass


def _run(cmd: list[str], timeout: int = 20) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as e:
        raise MacError("This only works on a Mac.") from e
    except subprocess.TimeoutExpired as e:
        raise MacError("The Mac took too long to respond.") from e
    if r.returncode != 0:
        err = r.stderr.strip()
        if "-1719" in err or "-25211" in err or "assistive" in err.lower():
            raise MacError("macOS needs Accessibility permission for Terminal (System Settings › "
                           "Privacy & Security › Accessibility).")
        raise MacError(err[-200:] or "command failed")
    return r.stdout.strip()


def _check(name: str) -> str:
    name = (name or "").strip()
    if not SAFE_NAME.match(name):
        raise MacError(f"'{name}' doesn't look like an app name.")
    return name


def open_app(name: str) -> str:
    name = _check(name)
    _run(["open", "-a", name])
    return f"Opened {name}."


def quit_app(name: str) -> str:
    name = _check(name)
    _run(["osascript", "-e", QUIT_SCRIPT, name])
    return f"Asked {name} to quit (it will ask about any unsaved work)."


def focus_app(name: str) -> str:
    name = _check(name)
    _run(["osascript", "-e", FOCUS_SCRIPT, name])
    return f"Switched to {name}."


def running_apps() -> str:
    return _run(["osascript", "-e", LIST_SCRIPT])


def arrange_window(mode: str) -> str:
    if mode not in ("left", "right", "full", "center"):
        raise MacError("Arrange mode must be left, right, full or center.")
    app = _run(["osascript", "-e", ARRANGE_SCRIPT, mode])
    return f"Moved the {app} window to the {mode}."


def open_launcher() -> None:
    """The apps screen: Launchpad on older macOS, the Apps view on newer, Finder as a fallback."""
    for cmd in (["open", "-a", "Launchpad"], ["open", "-a", "Apps"], ["open", "/Applications"]):
        try:
            _run(cmd, timeout=5)
            return
        except MacError:
            continue


def mission_control() -> None:
    try:
        _run(["open", "-a", "Mission Control"], timeout=5)
    except MacError:
        pass
