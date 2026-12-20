import os
import tempfile
from pathlib import Path

os.environ.setdefault("ARIA_HOME", tempfile.mkdtemp())

from aria import auth
from aria.browser import ChromeAgent, format_snapshot, host_matches, is_risky
from aria.config import DEFAULTS, _merge
from aria.documents import DocumentIndex, chunk_text
from aria.llm import ClaudeBackend, OllamaBackend
from aria.voice import clean_for_speech


def test_password_hash_roundtrip():
    h = auth.make_hash("correct horse")
    assert auth.verify_hash("correct horse", h)
    assert not auth.verify_hash("wrong", h)


def test_config_merge_keeps_defaults():
    cfg = _merge(DEFAULTS, {"brain": {"mode": "claude"}})
    assert cfg["brain"]["mode"] == "claude"
    assert cfg["brain"]["local_model"] == DEFAULTS["brain"]["local_model"]


def test_claude_conversion_merges_tool_results():
    msgs = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "a", "name": "x", "args": {}}, {"id": "b", "name": "y", "args": {"q": 1}}]},
        {"role": "tool", "tool_call_id": "a", "name": "x", "content": "1"},
        {"role": "tool", "tool_call_id": "b", "name": "y", "content": "2"},
        {"role": "user", "content": "next"},
    ]
    out = ClaudeBackend.convert(msgs)
    assert [m["role"] for m in out] == ["user", "assistant", "user"]
    last = out[2]["content"]
    assert [b["type"] for b in last] == ["tool_result", "tool_result", "text"]
    assert out[1]["content"][1]["input"] == {"q": 1}


def test_ollama_conversion():
    msgs = [{"role": "user", "content": "hi"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "a", "name": "x", "args": {"k": 1}}]},
            {"role": "tool", "tool_call_id": "a", "name": "x", "content": "res"}]
    out = OllamaBackend.convert("sys", msgs)
    assert out[0] == {"role": "system", "content": "sys"}
    assert out[2]["tool_calls"][0]["function"] == {"name": "x", "arguments": {"k": 1}}
    assert out[3]["tool_name"] == "x"


def test_chunking_overlaps_and_covers():
    text = ("Sentence number %d is here. " * 300) % tuple(range(300))
    chunks = chunk_text(text, size=500, overlap=100)
    assert len(chunks) > 5
    assert all(len(c) <= 500 for c in chunks)
    assert "Sentence number 299" in chunks[-1]


def _fake_embed(texts):
    vocab = ["neural", "network", "essay", "history", "resume", "python"]
    return [[t.lower().count(w) + 0.01 for w in vocab] for t in texts]


def test_index_search_and_access_control(tmp_path):
    docs = tmp_path / "Docs"
    docs.mkdir()
    (docs / "ml.md").write_text("Neural network notes. A neural network learns weights.")
    (docs / "hist.txt").write_text("History essay draft about Federation.")
    (docs / ".hidden.txt").write_text("secret")
    cfg = _merge(DEFAULTS, {"documents": {"folders": [str(docs)]}})
    idx = DocumentIndex(cfg, _fake_embed, db_path=tmp_path / "i.db")
    stats = idx.update()
    assert stats["total_files"] == 2
    assert idx.search("neural network")[0]["path"].endswith("ml.md")
    assert idx.keyword_search("federation")[0]["path"].endswith("hist.txt")
    assert idx.update()["indexed_now"] == 0  # unchanged files skipped
    assert idx.is_allowed(docs / "ml.md")
    assert not idx.is_allowed("/etc/passwd")
    assert "Not allowed" in idx.read("/etc/passwd")
    assert idx.find_files("hist")[0].endswith("hist.txt")


def test_risky_detection():
    assert is_risky({"tag": "button", "label": "Submit application"})
    assert is_risky({"tag": "input", "type": "submit", "label": "Continue"})
    assert not is_risky({"tag": "input", "type": "submit", "label": "Search"})
    assert not is_risky({"tag": "button", "label": "Next"})
    assert not is_risky({"tag": "a", "label": "Graduate Software Engineer — Atlassian · Posted 2d ago in Sydney"})
    assert is_risky({"tag": "a", "label": "Send message"})


def test_host_matching():
    assert host_matches("https://canvas.sydney.edu.au/courses/1", ["canvas.sydney.edu.au"])
    assert not host_matches("https://www.seek.com.au/", ["canvas.sydney.edu.au"])
    assert not host_matches("https://evilcanvas.sydney.edu.au.example.com", ["canvas.sydney.edu.au"])


def test_snapshot_format():
    s = format_snapshot("https://x", "T", [{"id": "0-1", "tag": "input", "type": "email", "label": "Email",
                                             "value": "", "required": True}], "body")
    assert '[0-1] input[email] "Email" required' in s


def test_canvas_blocked_and_password_refused():
    cfg = _merge(DEFAULTS, {})
    asked = []
    agent = ChromeAgent(cfg, lambda p: False, lambda q: "", lambda m: asked.append(m) or True, lambda m: None)

    class FakePage:
        url = "https://canvas.sydney.edu.au/courses/1/assignments/2"
        def is_closed(self): return False
    agent.page = FakePage()
    agent.ctx = object()
    agent.elements = {"0-1": {"id": "0-1", "tag": "button", "label": "Submit Assignment"},
                      "0-2": {"id": "0-2", "tag": "input", "type": "password", "label": "Password"}}
    assert agent.execute("click", {"element_id": "0-1"}).startswith("Blocked")
    assert "off-limits" in agent.execute("type_text", {"element_id": "0-2", "text": "x"})
    assert asked == []  # blocked before even asking


def test_speech_cleanup():
    assert clean_for_speech("**Due:** see [Canvas](https://x.y)\n- item") == "Due: see Canvas item"


def test_config_template_parses():
    import yaml
    from aria.config import TEMPLATES
    cfg = yaml.safe_load((TEMPLATES / "config.yaml").read_text())
    assert cfg["voice"]["tts_voice"] == "Karen" and cfg["email"]["default_account"] == "mail"
    assert yaml.safe_load((TEMPLATES / "profile.yaml").read_text())["location"]
