"""Long-term memory and skills, kept as plain Markdown files you can read and edit.

memory.md  — facts and preferences about you ("prefers short answers", "majoring in CS").
skills/    — reusable recipes for things you do often (one SKILL.md per skill).

Design choices from what we learned about other assistants:
- Memories come from YOUR words. The periodic review reads only your messages, never emails,
  web pages or chats, so a malicious message can't plant a "memory".
- Skills are written by Mars only with your approval, and never downloaded from the internet
  (community skill stores have been found to contain malware).
"""
from __future__ import annotations

import datetime as dt
import json
import re
import threading
from pathlib import Path

from .config import ARIA_HOME

MAX_FACT = 300
REVIEW_EVERY = 8  # user turns


def _clean(text: str, limit: int) -> str:
    return re.sub(r"\s+", " ", text or "").strip()[:limit]


class Memory:
    def __init__(self, home: Path = ARIA_HOME):
        self.path = home / "memory.md"
        self._lock = threading.Lock()

    def facts(self) -> list[str]:
        if not self.path.exists():
            return []
        return [line[2:].strip() for line in self.path.read_text().splitlines() if line.startswith("- ")]

    def add(self, fact: str) -> str | None:
        fact = _clean(fact, MAX_FACT).rstrip(".")
        if len(fact) < 3:
            return None
        with self._lock:
            existing = self.facts()
            key = re.sub(r"\W+", " ", fact.lower()).strip()
            for f in existing:
                if re.sub(r"\W+", " ", re.sub(r"\s*\(\d{4}-\d\d-\d\d\)$", "", f).lower()).strip() == key:
                    return None  # already known
            if not self.path.exists():
                self.path.write_text("# What Mars knows about you\n\nEdit or delete any line. "
                                     "Mars reads this at the start of every chat.\n\n")
            with open(self.path, "a") as f:
                f.write(f"- {fact} ({dt.date.today().isoformat()})\n")
        return fact

    def forget(self, query: str) -> int:
        q = _clean(query, 200).lower()
        if not q or not self.path.exists():
            return 0
        with self._lock:
            lines = self.path.read_text().splitlines()
            keep = [l for l in lines if not (l.startswith("- ") and q in l.lower())]
            self.path.write_text("\n".join(keep) + "\n")
        return len(lines) - len(keep)

    def for_prompt(self, limit: int = 3000) -> str:
        text = "\n".join(f"- {f}" for f in self.facts())
        return text[-limit:] if text else "(nothing yet)"


REVIEW_PROMPT = """Below are things the user said to their assistant. List durable facts or preferences
about the user that would help in future chats (their studies, goals, people they mention by role,
how they like answers, recurring tasks). Skip one-off requests, anything sensitive (health, passwords,
money details, other people's private info) and anything already in the known list.
Reply with ONLY a JSON array of short strings, e.g. ["Prefers short answers"]. Reply [] if nothing.

Already known:
{known}

User's messages:
{messages}"""


def review(brain, memory: Memory, user_messages: list[str]) -> list[str]:
    """Ask the AI which durable facts the user's own messages reveal; save them."""
    if not user_messages:
        return []
    prompt = REVIEW_PROMPT.format(known=memory.for_prompt(1500),
                                  messages="\n".join(f"- {_clean(m, 500)}" for m in user_messages[-REVIEW_EVERY:]))
    reply = brain.chat("You extract user preferences. Output JSON only.",
                       [{"role": "user", "content": prompt}], [])
    m = re.search(r"\[.*\]", reply.text or "", re.S)
    if not m:
        return []
    try:
        items = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    saved = []
    for it in items[:5]:
        if isinstance(it, str):
            fact = memory.add(it)
            if fact:
                saved.append(fact)
    return saved


class Skills:
    NAME = re.compile(r"^[a-z0-9][a-z0-9-]{1,48}$")

    def __init__(self, home: Path = ARIA_HOME):
        self.dir = home / "skills"

    @staticmethod
    def slug(name: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:48]

    def list(self) -> list[tuple[str, str]]:
        out = []
        for p in sorted(self.dir.glob("*/SKILL.md")) if self.dir.exists() else []:
            m = re.search(r"^description:\s*(.+)$", p.read_text(), re.M)
            out.append((p.parent.name, m.group(1).strip() if m else ""))
        return out

    def get(self, name: str) -> str | None:
        p = self.dir / self.slug(name) / "SKILL.md"
        return p.read_text() if p.exists() else None

    def render(self, name: str, description: str, steps: str) -> str:
        return (f"---\nname: {self.slug(name)}\ndescription: {_clean(description, 200)}\n---\n\n"
                f"{steps.strip()}\n")

    def save(self, name: str, description: str, steps: str) -> Path:
        slug = self.slug(name)
        if not self.NAME.match(slug):
            raise ValueError("Skill names use letters, numbers and dashes.")
        d = self.dir / slug
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text(self.render(name, description, steps))
        return d / "SKILL.md"
