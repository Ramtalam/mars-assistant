import os
import queue
import tempfile

os.environ.setdefault("ARIA_HOME", tempfile.mkdtemp())

import numpy as np
import pytest

from aria.browser import ChromeAgent
from aria.config import DEFAULTS, _merge
from aria.ed import Ed, EdError
from aria.gestures import GestureLogic, HandFrame
from aria.voice import BackgroundListener, Segmenter, parse_wake, wake_pattern

CFG = _merge(DEFAULTS, {})
PAT = wake_pattern([CFG["voice"]["wake_word"]] + CFG["voice"]["wake_variants"])


# ---------------------------------------------------------------- wake word
@pytest.mark.parametrize("heard,cmd", [
    ("Mars, what's due this week?", "what's due this week?"),
    ("Hey Mars can you summarise my emails", "can you summarise my emails"),
    ("um, okay Mars. Open WhatsApp.", "Open WhatsApp."),
    ("Marz, check Ed", "check Ed"),
    ("Mars?", ""),
])
def test_wake_word_detected(heard, cmd):
    assert parse_wake(heard, PAT) == cmd


@pytest.mark.parametrize("heard", [
    "I watched a documentary about Mars yesterday",
    "Marshall said the quiz is on Tuesday",
    "my assignment is due in March",
    "Thank you.",
])
def test_not_for_us(heard):
    assert parse_wake(heard, PAT) is None


class FakeVoice:
    def __init__(self):
        self.said = []

    def speak(self, t): self.said.append(t)
    def is_speaking(self): return False


def make_listener():
    ev = queue.Queue()
    v = FakeVoice()
    return BackgroundListener(v, ev, CFG), ev, v


def test_listener_passes_only_wake_commands_and_follow_ups():
    lst, ev, v = make_listener()
    lst.handle_text("so then we went to the shops", 100.0)
    assert ev.empty()                                   # discarded
    lst.handle_text("Mars, what's on Ed today?", 101.0)
    assert ev.get_nowait() == ("voice", "what's on Ed today?")
    lst.follow_up_until = 120.0                         # Aria just replied
    lst.handle_text("Thank you.", 110.0)                # Whisper noise hallucination
    assert ev.empty()
    lst.handle_text("and what about COMP2123", 111.0)   # follow-up, no wake word needed
    assert ev.get_nowait() == ("voice", "and what about COMP2123")
    lst.handle_text("and another thing", 112.0)         # window used up
    assert ev.empty()


def test_wake_word_alone_asks_yes():
    lst, ev, v = make_listener()
    lst.handle_text("Mars", 5.0)
    assert v.said == ["Yes?"] and ev.empty() and lst._follow_pending


def test_segmenter_cuts_one_utterance():
    rate, frame = 16000, 480
    rng = np.random.default_rng(0)
    silence = lambda s: (rng.normal(0, 0.001, int(rate * s))).astype(np.float32)
    t = np.arange(int(rate * 1.0)) / rate
    speech = (0.2 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    audio = np.concatenate([silence(1.0), speech, silence(1.2)])
    seg, out = Segmenter(), []
    for i in range(0, len(audio) - frame + 1, frame):
        r = seg.feed(audio[i:i + frame])
        if r is not None:
            out.append(r)
    assert len(out) == 1 and 0.9 * rate < len(out[0]) < 2.2 * rate


# ---------------------------------------------------------------- gestures
def hand(cx=0.5, cy=0.5, pinch=False):
    pts = [(cx, cy)] * 21
    pts[0] = (cx, cy + 0.2)            # wrist
    pts[9] = (cx, cy)                  # middle knuckle (hand centre)
    pts[8] = (cx - 0.05, cy - 0.15)    # index tip
    pts[4] = (pts[8][0] + 0.01, pts[8][1]) if pinch else (cx + 0.12, cy - 0.02)
    return pts


def feed(logic, gesture, t0, secs, **kw):
    acts, t = [], t0
    while t < t0 + secs:
        acts += logic.update(HandFrame(t=t, gesture=gesture, landmarks=hand(**kw)))
        t += 0.05
    return acts, t


def test_palm_hold_fires_once_until_released():
    g = GestureLogic()
    acts, t = feed(g, "Open_Palm", 0, 2.5)
    assert acts == [("event", "mute_toggle")]
    acts, t = feed(g, None, t, 1.2)
    acts, t = feed(g, "Closed_Fist", t, 1.0)
    assert acts == [("event", "stop_speaking")]


def test_swipe_right_switches_desktop():
    g = GestureLogic()
    acts, t = [], 0.0
    for i in range(8):  # hand moves to the user's right = camera x decreasing
        acts += g.update(HandFrame(t=t, gesture="Open_Palm", landmarks=hand(cx=0.7 - i * 0.05)))
        t += 0.04
    assert ("key", "ctrl+right") in acts and ("event", "mute_toggle") not in acts


def test_mouse_mode_moves_and_clicks_once_per_pinch():
    g = GestureLogic()
    acts, t = feed(g, "Victory", 0, 1.0)
    assert ("mode", "mouse") in acts
    acts, t = feed(g, "Pointing_Up", t, 0.3)
    assert all(a[0] == "move" for a in acts)
    acts, t = feed(g, None, t, 0.5, pinch=True)
    assert acts.count(("down",)) == 1 and ("up",) not in acts      # holding = dragging
    acts, t = feed(g, None, t, 0.3)
    assert acts.count(("up",)) == 1                                # release drops it
    acts, _ = feed(g, None, t, 0.2, pinch=True)
    assert g.update(HandFrame(t=99)) == [("up",)]                  # hand lost mid-drag: never stuck


def test_app_gestures():
    g = GestureLogic()
    acts, t = feed(g, "Thumb_Down", 0, 1.0)
    assert acts == [("system", "close_window")]
    acts, t = feed(g, None, t, 1.2)
    acts, t = feed(g, "ILoveYou", t, 1.0)
    assert acts[:2] == [("system", "launcher"), ("mode", "mouse")] and g.mode == "mouse"
    assert all(a[0] == "move" for a in acts[2:])  # then the cursor follows your finger
    g2 = GestureLogic()
    acts, _ = feed(g2, "Pointing_Up", 0, 1.0)
    assert acts == [("system", "mission_control")]


def test_no_hand_resets():
    g = GestureLogic()
    feed(g, "Open_Palm", 0, 0.4)
    assert g.update(HandFrame(t=1.0)) == [] and g.hold_name is None


# ---------------------------------------------------------------- Ed
class FakeResp:
    def __init__(self, data, code=200): self.data, self.status_code = data, code
    def json(self): return self.data


class FakeSession:
    def __init__(self): self.calls = []

    def get(self, url, params=None, timeout=None, headers=None):
        self.calls.append((url, params, headers))
        if url.endswith("/user"):
            return FakeResp({"courses": [
                {"course": {"id": 11, "code": "COMP2123", "name": "Data Structures", "year": 2025, "status": "archived"}},
                {"course": {"id": 22, "code": "COMP2123", "name": "Data Structures", "year": 2026, "status": "active"}},
                {"course": {"id": 33, "code": "INFO1110", "name": "Intro Programming", "year": 2026, "status": "active"}}]})
        if url.endswith("/courses/22/threads"):
            return FakeResp({"threads": [
                {"id": 1, "number": 5, "title": "Q3 complexity bound?", "type": "question", "is_answered": False,
                 "category": "Assignment 1", "reply_count": 0, "document": "Is O(n log n) needed for question 3?"},
                {"id": 2, "number": 6, "title": "Lab room change", "type": "announcement", "category": "General",
                 "reply_count": 3, "document": "Labs move to SIT"}]})
        if url.endswith("/threads/1"):
            return FakeResp({"thread": {"id": 1, "number": 5, "title": "Q3 complexity bound?", "type": "question",
                                        "category": "Assignment 1", "user_id": 7, "document": "Is O(n log n) needed?",
                                        "answers": [{"type": "answer", "user_id": 9, "is_endorsed": True,
                                                     "document": "Yes, aim for O(n log n).", "comments": [
                                                         {"type": "comment", "user_id": 7, "document": "Thanks!"}]}]},
                             "users": [{"id": 7, "course_role": "student"}, {"id": 9, "course_role": "staff"}]})
        return FakeResp({}, 404)


def test_ed_resolves_current_course_and_reads():
    s = FakeSession()
    ed = Ed("tok", "au", session=s)
    assert ed.resolve("comp 2123") == 22
    out = ed.recent("COMP2123", unanswered_only=True)
    assert "Q3 complexity bound?" in out and "Lab room change" not in out and "unanswered" in out
    assert "#5" in ed.search("COMP2123", "question 3 complexity")
    th = ed.thread(1)
    assert "[ANSWER by STAFF ✔ endorsed] Yes, aim for O(n log n)." in th and "comment by student" in th
    assert s.calls[0][0].startswith("https://au.edstem.org/api") and s.calls[0][2]["Authorization"] == "Bearer tok"


def test_ed_errors():
    with pytest.raises(EdError):
        Ed(None).courses()
    with pytest.raises(EdError):
        Ed("tok", session=FakeSession()).resolve("MATH9999")


# ---------------------------------------------------------------- WhatsApp send gate
def test_enter_in_chat_box_needs_approval_and_shows_text():
    asked = []
    agent = ChromeAgent(CFG, lambda p: False, lambda q: "", lambda m: asked.append(m) or False, lambda m: None)

    class FakeLoc:
        def __init__(self): self.pressed = False
        def fill(self, *_a, **_k): pass
        def press(self, *_a, **_k): self.pressed = True

    loc = FakeLoc()

    class FakePage:
        url = "https://web.whatsapp.com/"
        def is_closed(self): return False

    agent.page, agent.ctx = FakePage(), object()
    agent.elements = {"0-9": {"id": "0-9", "tag": "div", "role": "textbox", "editable": True, "label": "Type a message"}}
    agent._locator = lambda eid: loc
    out = agent.execute("type_text", {"element_id": "0-9", "text": "See you at 2pm!", "press_enter": True})
    assert "declined" in out and not loc.pressed
    assert "See you at 2pm!" in asked[0]


# ---------------------------------------------------------------- Mac app control
def test_mac_app_control_builds_safe_commands(monkeypatch):
    from aria import macos

    calls = []
    monkeypatch.setattr(macos, "_run", lambda cmd, timeout=20: calls.append(cmd) or "Safari")
    assert macos.open_app("Spotify") == "Opened Spotify."
    macos.quit_app("Microsoft Word")
    assert macos.arrange_window("left") == "Moved the Safari window to the left."
    assert calls[0] == ["open", "-a", "Spotify"]
    assert calls[1][-1] == "Microsoft Word" and "quit" in calls[1][2]   # name passed as data, not code
    with pytest.raises(macos.MacError):
        macos.open_app('Evil"; do shell script "rm -rf ~')
    with pytest.raises(macos.MacError):
        macos.arrange_window("upside-down")
