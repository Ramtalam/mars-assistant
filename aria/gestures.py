"""Hand control through your webcam (MediaPipe gesture recognizer, runs on your Mac).

Command mode (default):
  ✋ open palm, hold   → mute / unmute the microphone
  ✊ fist, hold        → stop Mars talking
  👍 thumbs up, hold   → says "yes" to Mars in the chat (never answers an approval box)
  👎 thumbs down, hold → close the current window (Cmd+W; apps still ask about unsaved work)
  🤟 love-you, hold    → open the apps screen and switch to mouse mode: point + pinch to open one
  ☝️ point up, hold    → Mission Control (see every window)
  swipe left / right  → switch desktop (Ctrl+← / Ctrl+→)
  swipe up / down     → scroll
  ✌️ victory, hold     → switch to mouse mode (and back)
Mouse mode:
  move index finger   → move the cursor
  pinch thumb+index   → click (pinch twice quickly = double-click)
  pinch, hold, move   → drag: move windows by their title bar, drag files

Gestures go to Aria through an internal queue, not as fake keypresses, so they can't
answer the keyboard-only approval prompts that guard sending emails and messages.
Mouse and swipe actions use the system (needs Accessibility permission for Terminal).
"""
from __future__ import annotations

import collections
import math
import queue
import threading
import time
import urllib.request
from dataclasses import dataclass

from .config import ARIA_HOME

MODEL_URLS = [
    "https://storage.googleapis.com/mediapipe-models/gesture_recognizer/gesture_recognizer/float16/1/gesture_recognizer.task",
    "https://storage.googleapis.com/mediapipe-tasks/gesture_recognizer/gesture_recognizer.task",
]
MODEL_PATH = ARIA_HOME / "models" / "gesture_recognizer.task"
HOLD_ACTIONS = {  # gesture → ("event", name) goes to Mars; ("system", name) runs on the Mac at once
    "Open_Palm": ("event", "mute_toggle"),
    "Closed_Fist": ("event", "stop_speaking"),
    "Thumb_Up": ("event", "yes"),
    "Thumb_Down": ("system", "close_window"),
    "Pointing_Up": ("system", "mission_control"),
}


@dataclass
class HandFrame:
    t: float
    gesture: str | None = None          # MediaPipe canned gesture name, e.g. "Open_Palm"
    landmarks: list | None = None       # 21 (x, y) points, normalised 0–1, camera orientation


def _dist(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


class GestureLogic:
    """Pure state machine (no camera): frames in, actions out."""

    HOLD_S = 0.6
    COOLDOWN_S = 1.0
    SWIPE_DIST = 0.22
    SWIPE_WINDOW_S = 0.45
    PINCH_ON, PINCH_OFF = 0.30, 0.45
    STILL = 0.06
    BOX = (0.2, 0.8)  # part of the camera view mapped to the whole screen in mouse mode

    def __init__(self, mouse: bool = True, swipes: bool = True):
        self.mouse_enabled, self.swipes_enabled = mouse, swipes
        self.mode = "commands"
        self.trail: collections.deque = collections.deque(maxlen=40)
        self.hold_name, self.hold_start, self.latched = None, 0.0, None
        self.cooldown_until = 0.0
        self.pinched = False

    def _reset_hand(self) -> None:
        self.trail.clear()
        self.hold_name, self.latched, self.pinched = None, None, False

    def update(self, f: HandFrame) -> list[tuple]:
        if not f.landmarks:
            release = [("up",)] if self.pinched else []  # never leave the mouse button stuck
            self._reset_hand()
            return release
        lm = f.landmarks
        cx, cy = 1 - lm[9][0], lm[9][1]  # mirrored so "right" is the user's right
        self.trail.append((f.t, cx, cy))
        actions: list[tuple] = []

        # mode switch: hold victory
        if self._held(f, "Victory") and self.mouse_enabled:
            release = [("up",)] if self.pinched else []
            self.pinched = False
            self.mode = "mouse" if self.mode == "commands" else "commands"
            self._fire(f.t, "Victory")
            return release + [("mode", self.mode)]

        if self.mode == "mouse":
            lo, hi = self.BOX
            x = min(1.0, max(0.0, ((1 - lm[8][0]) - lo) / (hi - lo)))
            y = min(1.0, max(0.0, (lm[8][1] - lo) / (hi - lo)))
            actions.append(("move", x, y))
            ratio = _dist(lm[4], lm[8]) / max(_dist(lm[0], lm[9]), 1e-6)
            if not self.pinched and ratio < self.PINCH_ON:
                self.pinched = True
                actions.append(("down",))   # press: a quick pinch is a click, pinch-and-move drags
            elif self.pinched and ratio > self.PINCH_OFF:
                self.pinched = False
                actions.append(("up",))
            return actions

        if f.t < self.cooldown_until:
            return actions

        # swipes
        if self.swipes_enabled:
            old = [p for p in self.trail if f.t - p[0] <= self.SWIPE_WINDOW_S]
            if len(old) >= 3:
                dx, dy = cx - old[0][1], cy - old[0][2]
                if abs(dx) > self.SWIPE_DIST and abs(dx) > 2 * abs(dy):
                    self._fire(f.t, None)
                    self.trail.clear()
                    return [("key", "ctrl+right" if dx > 0 else "ctrl+left")]
                if abs(dy) > self.SWIPE_DIST and abs(dy) > 2 * abs(dx):
                    self._fire(f.t, None)
                    self.trail.clear()
                    return [("scroll", 6 if dy < 0 else -6)]  # hand up = scroll up

        # holds
        if self._held(f, "ILoveYou") and self.mouse_enabled:
            self._fire(f.t, "ILoveYou")
            self.mode = "mouse"
            return [("system", "launcher"), ("mode", "mouse")]
        for name, action in HOLD_ACTIONS.items():
            if self._held(f, name):
                self._fire(f.t, name)
                return [action]
        return actions

    def _held(self, f: HandFrame, name: str) -> bool:
        if f.gesture != name:
            if self.hold_name == name:
                self.hold_name = None
            if self.latched == name:
                self.latched = None  # gesture released: can fire again next time
            return False
        if self.latched == name or f.t < self.cooldown_until:
            return False
        if self.hold_name != name:
            self.hold_name, self.hold_start = name, f.t
            return False
        recent = [p for p in self.trail if f.t - p[0] <= 0.3]
        moved = max((_dist((p[1], p[2]), (recent[-1][1], recent[-1][2])) for p in recent), default=0)
        return f.t - self.hold_start >= self.HOLD_S and moved < self.STILL

    def _fire(self, t: float, name: str | None) -> None:
        self.cooldown_until = t + self.COOLDOWN_S
        self.latched, self.hold_name = name, None


def ensure_model(log=print) -> str:
    if MODEL_PATH.exists():
        return str(MODEL_PATH)
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    for url in MODEL_URLS:
        try:
            log("(downloading hand-tracking model, ~8 MB, one time)")
            urllib.request.urlretrieve(url, MODEL_PATH)
            return str(MODEL_PATH)
        except Exception:
            continue
    raise RuntimeError("Couldn't download the hand-tracking model. Check your internet connection.")


class GestureController(threading.Thread):
    def __init__(self, cfg: dict, events: queue.Queue, log=print, preview: bool = False):
        super().__init__(daemon=True)
        g = cfg.get("gestures", {})
        self.events, self.log, self.preview = events, log, preview
        self.camera = int(g.get("camera_index", 0))
        self.logic = GestureLogic(mouse=g.get("mouse", True), swipes=g.get("swipes", True))
        self.smooth = float(g.get("mouse_smoothing", 0.35))
        self._stop = threading.Event()
        self._cursor = None
        self._gui = None

    def stop(self) -> None:
        self._stop.set()

    def _pyautogui(self):
        if self._gui is None:
            import pyautogui

            pyautogui.FAILSAFE = False  # we clamp to the screen ourselves
            pyautogui.PAUSE = 0
            self._gui = pyautogui
        return self._gui

    def apply(self, actions: list[tuple]) -> None:
        for a in actions:
            kind = a[0]
            if kind == "event":
                self.events.put(("gesture", a[1]))
            elif kind == "mode":
                self.events.put(("gesture", "mode_" + a[1]))
                self._cursor = None
            elif kind == "move":
                gui = self._pyautogui()
                w, h = gui.size()
                tx, ty = a[1] * (w - 2) + 1, a[2] * (h - 2) + 1
                if self._cursor is None:
                    self._cursor = (tx, ty)
                cx = self._cursor[0] + self.smooth * (tx - self._cursor[0])
                cy = self._cursor[1] + self.smooth * (ty - self._cursor[1])
                self._cursor = (cx, cy)
                gui.moveTo(cx, cy, _pause=False)
            elif kind == "system":
                self.system(a[1])
            elif kind == "down":
                self._pyautogui().mouseDown()
            elif kind == "up":
                self._pyautogui().mouseUp()
            elif kind == "key":
                self._pyautogui().hotkey(*a[1].split("+"))
            elif kind == "scroll":
                self._pyautogui().scroll(a[1])

    def system(self, name: str) -> None:
        from . import macos

        if name == "close_window":
            self._pyautogui().hotkey("command", "w")
        elif name == "launcher":
            macos.open_launcher()
        elif name == "mission_control":
            macos.mission_control()
        self.events.put(("gesture", "did_" + name))

    def run(self) -> None:
        try:
            self._loop()
        except Exception as e:
            self.log(f"(hand control stopped: {e})")

    def _loop(self) -> None:
        import cv2
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision

        opts = vision.GestureRecognizerOptions(
            base_options=BaseOptions(model_asset_path=ensure_model(self.log)),
            running_mode=vision.RunningMode.VIDEO, num_hands=1,
            min_hand_detection_confidence=0.6, min_tracking_confidence=0.5)
        cap = cv2.VideoCapture(self.camera)
        if not cap.isOpened():
            raise RuntimeError("can't open the camera — allow Terminal in System Settings › Privacy & "
                               "Security › Camera")
        last_ts = 0
        with vision.GestureRecognizer.create_from_options(opts) as rec:
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok:
                    time.sleep(0.05)
                    continue
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                ts = max(last_ts + 1, int(time.monotonic() * 1000))
                last_ts = ts
                res = rec.recognize_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), ts)
                hf = HandFrame(t=ts / 1000)
                if res.hand_landmarks:
                    hf.landmarks = [(p.x, p.y) for p in res.hand_landmarks[0]]
                    if res.gestures and res.gestures[0]:
                        top = res.gestures[0][0]
                        hf.gesture = top.category_name if top.score >= 0.6 else None
                self.apply(self.logic.update(hf))
                if self.preview:
                    label = f"{self.logic.mode} | {hf.gesture or '-'}"
                    disp = cv2.flip(frame, 1)
                    for x, y in hf.landmarks or []:
                        cv2.circle(disp, (int((1 - x) * disp.shape[1]), int(y * disp.shape[0])), 3, (90, 70, 230), -1)
                    cv2.putText(disp, label, (16, 36), cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2)
                    cv2.imshow("Aria hand control (q to quit)", disp)
                    if cv2.waitKey(1) & 0xFF == ord("q"):
                        break
        cap.release()
        if self.preview:
            cv2.destroyAllWindows()
