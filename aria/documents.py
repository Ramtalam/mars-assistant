"""Local document index: extract text, chunk, embed with a local model, search.

Everything stays on your Mac (SQLite at ~/.aria/index.db, embeddings via Ollama).
If Ollama isn't running, search falls back to keyword matching.
"""
from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from typing import Callable, Iterator

import numpy as np

from .config import INDEX_DB, expand

Embedder = Callable[[list[str]], list[list[float]]]


def extract_text(path: Path) -> str:
    ext = path.suffix.lower()
    try:
        if ext == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            return "\n".join((page.extract_text() or "") for page in reader.pages)
        if ext == ".docx":
            import docx

            d = docx.Document(str(path))
            parts = [p.text for p in d.paragraphs]
            for table in d.tables:
                for row in table.rows:
                    parts.append(" | ".join(c.text for c in row.cells))
            return "\n".join(parts)
        if ext == ".pptx":
            from pptx import Presentation

            prs = Presentation(str(path))
            parts = []
            for i, slide in enumerate(prs.slides, 1):
                parts.append(f"[Slide {i}]")
                for shape in slide.shapes:
                    if shape.has_text_frame:
                        parts.append(shape.text_frame.text)
                if slide.has_notes_slide:
                    parts.append("Notes: " + slide.notes_slide.notes_text_frame.text)
            return "\n".join(parts)
        if ext in (".txt", ".md", ".csv", ".json", ".py", ".tex"):
            return path.read_text(errors="ignore")
    except Exception as e:
        return f"[could not read {path.name}: {e}]"
    return ""


def chunk_text(text: str, size: int = 1200, overlap: int = 200) -> list[str]:
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        return []
    chunks, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):  # try to break at a paragraph or sentence
            cut = max(text.rfind("\n\n", start, end), text.rfind(". ", start, end))
            if cut > start + size // 2:
                end = cut + 1
        chunks.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [c for c in chunks if c]


class DocumentIndex:
    def __init__(self, cfg: dict, embedder: Embedder | None, db_path: Path = INDEX_DB):
        self.cfg = cfg["documents"]
        self.embedder = embedder
        self.roots = [expand(f) for f in self.cfg["folders"]]
        self.db = sqlite3.connect(str(db_path))
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, mtime REAL, size INTEGER);
            CREATE TABLE IF NOT EXISTS chunks (
                id INTEGER PRIMARY KEY, path TEXT, idx INTEGER, text TEXT, emb BLOB);
            CREATE INDEX IF NOT EXISTS chunks_path ON chunks(path);
        """)
        self._matrix = None  # cached (ids, paths, texts, matrix)

    # ---- access control -------------------------------------------------
    def is_allowed(self, path: str | Path) -> bool:
        p = expand(str(path))
        return any(p == r or r in p.parents for r in self.roots)

    # ---- indexing ---------------------------------------------------------
    def iter_files(self) -> Iterator[Path]:
        exts = {e.lower() for e in self.cfg["extensions"]}
        exclude = set(self.cfg["exclude_dirs"])
        max_bytes = self.cfg["max_file_mb"] * 1024 * 1024
        for root in self.roots:
            if not root.exists():
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in exclude]
                for fn in filenames:
                    if fn.startswith(".") or fn.startswith("~$"):
                        continue
                    p = Path(dirpath) / fn
                    if p.suffix.lower() in exts:
                        try:
                            if p.stat().st_size <= max_bytes:
                                yield p
                        except OSError:
                            continue

    def _embed(self, texts: list[str]) -> list[np.ndarray | None]:
        if not self.embedder:
            return [None] * len(texts)
        out: list[np.ndarray | None] = []
        for i in range(0, len(texts), 32):
            batch = texts[i:i + 32]
            try:
                vecs = self.embedder(batch)
            except Exception:
                self.embedder = None  # stop trying for this session
                return out + [None] * (len(texts) - len(out))
            for v in vecs:
                a = np.asarray(v, dtype=np.float32)
                n = np.linalg.norm(a)
                out.append(a / n if n else a)
        return out

    def update(self, progress: Callable[[str], None] | None = None) -> dict:
        known = dict(self.db.execute("SELECT path, mtime FROM files").fetchall())
        seen, added, skipped = set(), 0, 0
        for p in self.iter_files():
            key = str(p)
            seen.add(key)
            try:
                st = p.stat()
            except OSError:
                continue
            if known.get(key) == st.st_mtime:
                skipped += 1
                continue
            if progress:
                progress(p.name)
            chunks = chunk_text(extract_text(p))
            embs = self._embed(chunks)
            self.db.execute("DELETE FROM chunks WHERE path=?", (key,))
            self.db.executemany(
                "INSERT INTO chunks(path, idx, text, emb) VALUES (?,?,?,?)",
                [(key, i, c, e.tobytes() if e is not None else None)
                 for i, (c, e) in enumerate(zip(chunks, embs))])
            self.db.execute("INSERT OR REPLACE INTO files VALUES (?,?,?)", (key, st.st_mtime, st.st_size))
            added += 1
            if added % 20 == 0:
                self.db.commit()
        removed = [k for k in known if k not in seen]
        for k in removed:
            self.db.execute("DELETE FROM chunks WHERE path=?", (k,))
            self.db.execute("DELETE FROM files WHERE path=?", (k,))
        self.db.commit()
        self._matrix = None
        total = self.db.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        return {"indexed_now": added, "unchanged": skipped, "removed": len(removed), "total_files": total}

    # ---- search -------------------------------------------------------------
    def _load_matrix(self):
        if self._matrix is None:
            rows = self.db.execute("SELECT id, path, text, emb FROM chunks WHERE emb IS NOT NULL").fetchall()
            if rows:
                mat = np.vstack([np.frombuffer(r[3], dtype=np.float32) for r in rows])
                self._matrix = ([r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows], mat)
            else:
                self._matrix = ([], [], [], None)
        return self._matrix

    def search(self, query: str, k: int = 6) -> list[dict]:
        _ids, paths, texts, mat = self._load_matrix()
        if mat is not None and self.embedder:
            q = self._embed([query])[0]
            if q is not None and q.shape[0] == mat.shape[1]:
                scores = mat @ q
                top = np.argsort(-scores)[:k]
                return [{"path": paths[i], "score": round(float(scores[i]), 3), "text": texts[i]} for i in top]
        return self.keyword_search(query, k)

    def keyword_search(self, query: str, k: int = 6) -> list[dict]:
        terms = [t for t in re.findall(r"\w+", query.lower()) if len(t) > 2]
        if not terms:
            return []
        like = " OR ".join("lower(text) LIKE ?" for _ in terms)
        rows = self.db.execute(f"SELECT path, text FROM chunks WHERE {like} LIMIT 2000",
                               [f"%{t}%" for t in terms]).fetchall()
        scored = []
        for path, text in rows:
            low = text.lower()
            s = sum(low.count(t) for t in terms) + 3 * sum(t in path.lower() for t in terms)
            scored.append((s, path, text))
        scored.sort(key=lambda x: -x[0])
        return [{"path": p, "score": s, "text": t} for s, p, t in scored[:k]]

    def find_files(self, pattern: str, limit: int = 40) -> list[str]:
        pat = pattern.lower()
        hits = []
        for p in self.iter_files():
            if pat in p.name.lower() or pat in str(p.parent).lower():
                hits.append(str(p))
                if len(hits) >= limit:
                    break
        return hits

    def read(self, path: str, offset: int = 0, length: int = 15000) -> str:
        p = expand(path)
        if not self.is_allowed(p):
            return f"Not allowed: {p} is outside your connected folders ({', '.join(map(str, self.roots))})."
        if not p.exists():
            return f"File not found: {p}"
        text = extract_text(p)
        part = text[offset:offset + length]
        more = f"\n\n[… {len(text) - offset - length} more characters; call again with offset={offset + length}]" \
            if len(text) > offset + length else ""
        return part + more
