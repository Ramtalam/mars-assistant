"""Chrome agent: drives a real Chrome window with Playwright, guided by the AI.

Safety built in (not configurable):
- Clicking submit/send/pay/post-style buttons, or pressing Enter in a form, needs your approval.
- Password fields are never typed into — you log in yourself in the window.
- On sites in `never_submit_on` (Canvas by default) those clicks are blocked outright.
- File uploads only from your connected folders, Aria downloads, or your resume.
"""
from __future__ import annotations

import csv
import datetime as dt
import re
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from .config import APPLICATIONS_LOG, expand
from .prompts import browser_system

RISKY_RE = re.compile(
    r"\b(submit|send|pay|purchase|buy|checkout|check out|place order|confirm|publish|post|delete|remove|"
    r"withdraw|sign up|register|accept|agree|finish|complete|transfer|book now|reply)\b", re.I)
SEARCHY_RE = re.compile(r"search|find|keyword|what|where|location|filter|query", re.I)

SNAPSHOT_JS = r"""
(prefix) => {
  const sel = 'a[href],button,input,select,textarea,summary,[role=button],[role=link],[role=checkbox],' +
    '[role=radio],[role=combobox],[role=option],[role=tab],[role=menuitem],[role=switch],[role=textbox],' +
    '[role=searchbox],[contenteditable=""],[contenteditable=true]';
  const visible = el => {
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0';
  };
  const clean = t => (t || '').replace(/\s+/g, ' ').trim().slice(0, 120);
  const labelFor = el => {
    let t = el.getAttribute('aria-label') || '';
    if (!t && el.labels && el.labels.length) t = Array.from(el.labels).map(l => l.innerText).join(' ');
    if (!t) {
      const lb = el.getAttribute('aria-labelledby');
      if (lb) t = lb.split(/\s+/).map(i => (document.getElementById(i) || {}).innerText || '').join(' ');
    }
    if (!t && !['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName)) t = el.innerText;
    if (!t && el.tagName === 'INPUT' && ['submit', 'button', 'reset'].includes(el.type)) t = el.value;
    if (!t) t = el.getAttribute('placeholder') || el.getAttribute('title') || el.getAttribute('alt') ||
                el.getAttribute('name') || '';
    return clean(t);
  };
  document.querySelectorAll('[data-aria-id]').forEach(e => e.removeAttribute('data-aria-id'));
  const out = [];
  let n = 0;
  for (const el of document.querySelectorAll(sel)) {
    if (n >= 200) break;
    if (el.type === 'hidden') continue;
    if (el.type !== 'file' && !visible(el)) continue;
    const id = prefix + (n++);
    el.setAttribute('data-aria-id', id);
    const tag = el.tagName.toLowerCase();
    const item = {id, tag, label: labelFor(el)};
    const role = el.getAttribute('role');
    if (role) item.role = role;
    if (tag === 'input') item.type = el.type;
    if (tag === 'a') item.href = (el.getAttribute('href') || '').slice(0, 100);
    if ((tag === 'input' || tag === 'textarea') && !['checkbox','radio','file','submit','button','password'].includes(el.type))
      item.value = (el.value || '').slice(0, 80);
    if (el.type === 'checkbox' || el.type === 'radio') item.checked = el.checked;
    if (['checkbox', 'radio', 'switch'].includes(role)) item.checked = el.getAttribute('aria-checked');
    if (tag === 'select') {
      item.value = el.options[el.selectedIndex] ? el.options[el.selectedIndex].text.trim() : '';
      item.options = Array.from(el.options).slice(0, 30).map(o => o.text.trim());
    }
    if (el.required || el.getAttribute('aria-required') === 'true') item.required = true;
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') item.disabled = true;
    if (el.closest('form')) item.in_form = true;
    if (el.isContentEditable) item.editable = true;
    out.push(item);
  }
  const text = (document.body ? document.body.innerText : '').replace(/\n{3,}/g, '\n\n');
  return {elements: out, text: text.slice(0, 5000), title: document.title};
}
"""

SNAPSHOT_MARK = "\n\n=== CURRENT PAGE ===\n"


def _s(desc: str, props: dict, required: list[str]) -> dict:
    return {"name": desc.split(":")[0], "description": desc.split(":", 1)[1].strip(),
            "parameters": {"type": "object", "properties": props, "required": required}}


EID = {"type": "string", "description": "Element id from the page list, e.g. '0-12'"}
TOOLS = [
    _s("navigate: Open a URL in the current tab.", {"url": {"type": "string"}}, ["url"]),
    _s("click: Click an element.", {"element_id": EID}, ["element_id"]),
    _s("type_text: Replace the text in an input/textarea with new text.",
       {"element_id": EID, "text": {"type": "string"},
        "press_enter": {"type": "boolean", "description": "Press Enter afterwards"}}, ["element_id", "text"]),
    _s("select_option: Choose an option in a <select> dropdown by its visible text.",
       {"element_id": EID, "option": {"type": "string"}}, ["element_id", "option"]),
    _s("set_checked: Tick or untick a checkbox/radio.",
       {"element_id": EID, "checked": {"type": "boolean"}}, ["element_id", "checked"]),
    _s("upload_file: Attach a file from the user's Mac to a file input.",
       {"element_id": EID, "file_path": {"type": "string"}}, ["element_id", "file_path"]),
    _s("scroll: Scroll the page.", {"direction": {"type": "string", "enum": ["up", "down"]}}, ["direction"]),
    _s("go_back: Go back to the previous page.", {}, []),
    _s("wait: Wait for the page to load or update.", {"seconds": {"type": "number"}}, ["seconds"]),
    _s("ask_user: Ask the user a question or to do something in the window (e.g. log in). Returns their answer.",
       {"question": {"type": "string"}}, ["question"]),
    _s("log_application: Record a job application in the user's tracker.",
       {"company": {"type": "string"}, "role": {"type": "string"}, "url": {"type": "string"},
        "status": {"type": "string", "description": "submitted / draft / skipped"},
        "notes": {"type": "string"}}, ["company", "role", "status"]),
    _s("finish: End the task with a summary for the user.",
       {"summary": {"type": "string"}, "success": {"type": "boolean"}}, ["summary"]),
]


def format_snapshot(url: str, title: str, elements: list[dict], text: str) -> str:
    lines = [f"URL: {url}", f"Title: {title}", "--- Interactive elements ---"]
    for e in elements:
        kind = e["tag"] + (f"[{e['type']}]" if e.get("type") else "") + (f"({e['role']})" if e.get("role") else "")
        extra = []
        if e.get("value"):
            extra.append(f'value="{e["value"]}"')
        if "checked" in e:
            extra.append(f"checked={e['checked']}")
        if e.get("options"):
            extra.append("options=" + " | ".join(e["options"]))
        if e.get("href") and not e.get("label"):
            extra.append(f"href={e['href']}")
        if e.get("required"):
            extra.append("required")
        if e.get("disabled"):
            extra.append("disabled")
        lines.append(f"[{e['id']}] {kind} \"{e.get('label', '')}\" {' '.join(extra)}".rstrip())
    lines += ["--- Page text (truncated) ---", text]
    return "\n".join(lines)


def is_risky(element: dict) -> bool:
    label = element.get("label", "")
    if element.get("type") == "submit" and not SEARCHY_RE.search(label):
        return True
    # Plain links with long text (job cards, articles) aren't action buttons.
    if element.get("tag") == "a" and not element.get("role") and len(label) > 40:
        return False
    return bool(RISKY_RE.search(label))


def host_matches(url: str, domains: list[str]) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in domains)


class ChromeAgent:
    def __init__(self, cfg: dict, allowed_path: Callable[[str], bool],
                 ask: Callable[[str], str], confirm: Callable[[str], bool], log: Callable[[str], None]):
        self.cfg = cfg
        self.bcfg = cfg["browser"]
        self.allowed_path = allowed_path
        self.ask = ask
        self.confirm = confirm
        self.log = log
        self.pw = None
        self.ctx = None
        self.page = None
        self.frames: dict[str, object] = {}
        self.elements: dict[str, dict] = {}
        self.pending_downloads: list = []
        self.last_text = ""  # what was last typed, shown in approval prompts
        self.downloads_dir = expand(self.bcfg["downloads_folder"])

    # ---- browser lifecycle ------------------------------------------------
    def start(self) -> None:
        if self.ctx:
            return
        from playwright.sync_api import sync_playwright

        self.downloads_dir.mkdir(parents=True, exist_ok=True)
        profile = expand(self.bcfg["chrome_profile_dir"])
        profile.mkdir(parents=True, exist_ok=True)
        self.pw = sync_playwright().start()
        opts = dict(headless=self.bcfg["headless"], no_viewport=True, accept_downloads=True,
                    args=["--start-maximized"])
        try:
            self.ctx = self.pw.chromium.launch_persistent_context(str(profile), channel="chrome", **opts)
        except Exception:
            self.log("Google Chrome not found — using Playwright's Chromium instead.")
            self.ctx = self.pw.chromium.launch_persistent_context(str(profile), **opts)
        self.ctx.on("page", self._on_new_page)
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        self.page.on("download", self.pending_downloads.append)

    def _on_new_page(self, page) -> None:
        page.on("download", self.pending_downloads.append)
        self.page = page

    def close(self) -> None:
        try:
            if self.ctx:
                self.ctx.close()
            if self.pw:
                self.pw.stop()
        except Exception:
            pass
        self.ctx = self.pw = self.page = None

    def _ensure_page(self):
        if self.page is None or self.page.is_closed():
            live = [p for p in self.ctx.pages if not p.is_closed()]
            self.page = live[-1] if live else self.ctx.new_page()
        return self.page

    # ---- observation ----------------------------------------------------------
    def snapshot(self) -> str:
        page = self._ensure_page()
        try:
            page.wait_for_load_state("domcontentloaded", timeout=8000)
        except Exception:
            pass
        self.frames, self.elements = {}, {}
        all_elements, texts = [], []
        for i, frame in enumerate(page.frames):
            if i > 0 and (frame.url in ("", "about:blank") or len(all_elements) >= 250):
                continue
            try:
                data = frame.evaluate(SNAPSHOT_JS, f"{i}-")
            except Exception:
                continue
            self.frames[str(i)] = frame
            for e in data["elements"]:
                self.elements[e["id"]] = e
            all_elements += data["elements"]
            if data["text"].strip():
                texts.append(data["text"] if i == 0 else f"[frame {i}] " + data["text"][:1500])
        return format_snapshot(page.url, page.title(), all_elements, "\n".join(texts)[:6000])

    def _locator(self, eid: str):
        frame = self.frames.get(str(eid).split("-")[0])
        if frame is None or eid not in self.elements:
            raise ValueError(f"No element '{eid}' on the current page. Use an id from the latest list.")
        return frame.locator(f'[data-aria-id="{eid}"]').first

    def _settle(self) -> None:
        time.sleep(0.6)
        try:
            self._ensure_page().wait_for_load_state("domcontentloaded", timeout=8000)
        except Exception:
            pass
        while self.pending_downloads:
            d = self.pending_downloads.pop(0)
            try:
                dest = self.downloads_dir / d.suggested_filename
                d.save_as(str(dest))
                self.log(f"⬇  Downloaded {dest}")
            except Exception as e:
                self.log(f"Download failed: {e}")

    # ---- guarded actions ------------------------------------------------------
    def _gate(self, element: dict, action: str) -> str | None:
        """Return an error string if the action is not allowed, else None."""
        url = self._ensure_page().url
        label = element.get("label") or element.get("id")
        if host_matches(url, self.bcfg.get("never_submit_on", [])):
            return (f"Blocked: Aria doesn't {action} '{label}' on {urlparse(url).hostname}. "
                    "Tell the user this final step is theirs to do.")
        typed = f"\nText being sent: “{self.last_text[:600]}”" if self.last_text else ""
        ok = self.confirm(f"{action.capitalize()} “{label}” on {urlparse(url).hostname}?{typed}\n"
                          "Look over the Chrome window first.")
        return None if ok else "The user declined. Don't retry this; ask what to change, or finish."

    def execute(self, name: str, args: dict) -> str:
        page = self._ensure_page()
        try:
            if name == "navigate":
                url = args["url"]
                if not re.match(r"https?://", url):
                    url = "https://" + url
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
            elif name == "click":
                el = self.elements.get(args["element_id"], {})
                if is_risky(el):
                    err = self._gate(el, "click")
                    if err:
                        return err
                self._locator(args["element_id"]).click(timeout=8000)
            elif name == "type_text":
                eid = args["element_id"]
                el = self.elements.get(eid, {})
                if el.get("type") == "password":
                    return "Password fields are off-limits. Use ask_user to have the user log in themselves."
                loc = self._locator(eid)
                try:
                    loc.fill(args["text"], timeout=8000)
                except Exception:
                    loc.click(timeout=5000)
                    page.keyboard.press("Meta+A")
                    page.keyboard.type(args["text"], delay=15)
                self.last_text = args["text"]
                if args.get("press_enter"):
                    searchy = el.get("type") == "search" or el.get("role") in ("searchbox", "combobox") \
                        or SEARCHY_RE.search(el.get("label", ""))
                    chat_box = el.get("editable") or el.get("role") == "textbox" or el.get("tag") == "textarea"
                    if (el.get("in_form") or chat_box) and not searchy:
                        err = self._gate({**el, "label": f"Enter in '{el.get('label', eid)}'"}, "press")
                        if err:
                            return err
                    loc.press("Enter")
            elif name == "select_option":
                loc = self._locator(args["element_id"])
                try:
                    loc.select_option(label=args["option"], timeout=5000)
                except Exception:
                    loc.select_option(value=args["option"], timeout=5000)
            elif name == "set_checked":
                el = self.elements.get(args["element_id"], {})
                if args["checked"] and RISKY_RE.search(el.get("label", "")) and \
                        re.search(r"agree|accept|terms|consent|declar", el.get("label", ""), re.I):
                    err = self._gate(el, "tick")
                    if err:
                        return err
                self._locator(args["element_id"]).set_checked(bool(args["checked"]), timeout=5000)
            elif name == "upload_file":
                path = expand(args["file_path"])
                resume = self.cfg.get("_resume_path")
                ok = path.exists() and (self.allowed_path(str(path)) or self.downloads_dir in path.parents
                                        or (resume and path == expand(resume)))
                if not ok:
                    return f"Can't upload {path}: it doesn't exist or is outside your connected folders."
                self._locator(args["element_id"]).set_input_files(str(path), timeout=8000)
                self.log(f"📎 Attached {path.name}")
            elif name == "scroll":
                page.mouse.wheel(0, 700 if args.get("direction") == "down" else -700)
            elif name == "go_back":
                page.go_back(timeout=15000)
            elif name == "wait":
                time.sleep(min(float(args.get("seconds", 2)), 15))
            elif name == "ask_user":
                return "User replied: " + (self.ask(args["question"]) or "(no answer)")
            elif name == "log_application":
                self._log_application(args)
                return "Logged."
            else:
                return f"Unknown tool {name}"
        except Exception as e:
            return f"Error: {str(e).splitlines()[0][:300]}"
        self._settle()
        return "OK"

    @staticmethod
    def _log_application(a: dict) -> None:
        new = not APPLICATIONS_LOG.exists()
        with open(APPLICATIONS_LOG, "a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["date", "company", "role", "status", "url", "notes"])
            w.writerow([dt.date.today().isoformat(), a.get("company", ""), a.get("role", ""),
                        a.get("status", ""), a.get("url", ""), a.get("notes", "")])

    # ---- the agent loop ---------------------------------------------------------
    @staticmethod
    def _prune(messages: list[dict]) -> None:
        for m in messages:
            c = m.get("content") or ""
            if SNAPSHOT_MARK in c:
                m["content"] = c.split(SNAPSHOT_MARK)[0] + "\n[older page view removed]"

    def run(self, task: str, backend, profile_text: str) -> str:
        self.start()
        system = browser_system(self.cfg, profile_text, str(self.downloads_dir))
        messages = [{"role": "user", "content": f"Task: {task}" + SNAPSHOT_MARK + self.snapshot()}]
        nudges = 0
        for step in range(self.bcfg["max_steps"]):
            reply = backend.chat(system, messages, TOOLS)
            messages.append({"role": "assistant", "content": reply.text, "tool_calls": reply.tool_calls})
            if reply.text:
                self.log(f"  💭 {reply.text[:200]}")
            if not reply.tool_calls:
                nudges += 1
                if nudges > 2:
                    return reply.text or "The browser agent stopped without a summary."
                messages.append({"role": "user", "content": "Continue with a tool call, or call finish."})
                continue
            finish = None
            for tc in reply.tool_calls:
                if tc["name"] == "finish":
                    finish = tc["args"]
                    result = "Finishing."
                else:
                    self.log(f"  → {tc['name']} {_short(tc['args'])}")
                    result = self.execute(tc["name"], tc["args"])
                messages.append({"role": "tool", "tool_call_id": tc["id"], "name": tc["name"], "content": result})
            if finish is not None:
                return finish.get("summary", "Done.")
            self._prune(messages)
            messages[-1]["content"] += SNAPSHOT_MARK + self.snapshot()
        return f"Stopped after {self.bcfg['max_steps']} steps without finishing. The Chrome window shows where it got to."


def _short(args: dict) -> str:
    s = ", ".join(f"{k}={str(v)[:60]!r}" for k, v in args.items())
    return s[:160]
