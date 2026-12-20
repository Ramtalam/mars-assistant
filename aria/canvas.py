"""Canvas LMS (USyd: canvas.sydney.edu.au) via your personal access token. Read-only."""
from __future__ import annotations

import datetime as dt
import re

import requests


class CanvasError(RuntimeError):
    pass


class Canvas:
    def __init__(self, base_url: str, token: str | None):
        self.base = base_url.rstrip("/")
        self.token = token

    @property
    def ready(self) -> bool:
        return bool(self.token)

    def _get(self, path: str, params: dict | None = None, max_pages: int = 10) -> list:
        if not self.token:
            raise CanvasError("No Canvas token set. Run `aria setup`, or ask me to check Canvas in Chrome instead.")
        url = path if path.startswith("http") else f"{self.base}{path}"
        headers = {"Authorization": f"Bearer {self.token}"}
        out: list = []
        for _ in range(max_pages):
            r = requests.get(url, headers=headers, params=params, timeout=20)
            if r.status_code == 401:
                raise CanvasError("Canvas rejected the token (expired or revoked). Make a new one and run `aria setup`.")
            r.raise_for_status()
            data = r.json()
            out.extend(data if isinstance(data, list) else [data])
            m = re.search(r'<([^>]+)>;\s*rel="next"', r.headers.get("Link", ""))
            if not m:
                break
            url, params = m.group(1), None
        return out

    def courses(self) -> list[dict]:
        rows = self._get("/api/v1/courses", {"enrollment_state": "active", "per_page": 50})
        return [{"id": c.get("id"), "name": c.get("name"), "code": c.get("course_code")}
                for c in rows if c.get("name")]

    def upcoming(self, days: int = 14) -> list[dict]:
        now = dt.datetime.now(dt.timezone.utc)
        rows = self._get("/api/v1/planner/items", {
            "start_date": now.isoformat(), "end_date": (now + dt.timedelta(days=days)).isoformat(),
            "per_page": 100})
        items = []
        for it in rows:
            p = it.get("plannable") or {}
            sub = it.get("submissions") or {}
            items.append({
                "course": it.get("context_name"),
                "type": it.get("plannable_type"),
                "title": p.get("title") or p.get("name"),
                "due": it.get("plannable_date"),
                "points": p.get("points_possible"),
                "submitted": sub.get("submitted") if isinstance(sub, dict) else None,
                "missing": sub.get("missing") if isinstance(sub, dict) else None,
                "url": (self.base + it["html_url"]) if str(it.get("html_url", "")).startswith("/") else it.get("html_url"),
            })
        items.sort(key=lambda x: x["due"] or "")
        return items

    def announcements(self, days: int = 14) -> list[dict]:
        course_ids = [c["id"] for c in self.courses()]
        if not course_ids:
            return []
        start = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).isoformat()
        params = [("context_codes[]", f"course_{cid}") for cid in course_ids] + [("start_date", start), ("per_page", 50)]
        rows = self._get("/api/v1/announcements", params)  # type: ignore[arg-type]
        return [{"title": a.get("title"), "posted": a.get("posted_at"),
                 "course": a.get("context_code"),
                 "message": re.sub(r"<[^>]+>", " ", a.get("message") or "")[:800]} for a in rows]
