"""The settings file shared with Priorwork and Octavo (~/.config/refolio/env): the same cases in all three tools."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from refolio import config, paths  # noqa: E402

SAMPLE = """# a comment
AI_URL=http://localhost:11434/v1
AI_MODEL="qwen2.5vl:7b"
AI_ALLOW='gpu-box, 192.168.0.5'
EMPTY=
  SPACED = value with spaces  
UNKNOWN_KEY=whatever
export NOT_A_KEY=1
not a line
HASH=a#b
"""


def test_parse_cases():
    d = config.parse(SAMPLE)
    assert d["AI_URL"] == "http://localhost:11434/v1"
    assert d["AI_MODEL"] == "qwen2.5vl:7b"                    # quotes taken off
    assert d["AI_ALLOW"] == "gpu-box, 192.168.0.5"
    assert d["EMPTY"] == ""
    assert d["SPACED"] == "value with spaces"
    assert d["UNKNOWN_KEY"] == "whatever"                     # kept, never used
    assert d["HASH"] == "a#b"                                 # # only starts a comment at the start of a line
    assert "export NOT_A_KEY" not in d and "NOT_A_KEY" not in d and len(d) == 7


def test_where_the_file_is(monkeypatch, tmp_path):
    monkeypatch.delenv("REFOLIO_CONFIG")
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert config.path() == os.path.join(os.path.expanduser("~"), ".config", "refolio", "env")
    if sys.platform.startswith("linux"):
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        assert config.path() == str(tmp_path / "refolio" / "env")


def test_environment_wins_then_file(monkeypatch, tmp_path):
    p = tmp_path / "env"
    monkeypatch.setenv("REFOLIO_CONFIG", str(p))
    p.write_text("REFOLIO_HOME=/from/file\nAI_URL=http://localhost:1/v1\n", encoding="utf-8")
    p.chmod(0o600)
    monkeypatch.delenv("REFOLIO_HOME")
    assert paths.home() == "/from/file"
    assert config.lookup("REFOLIO_HOME") == ("/from/file", "file")
    monkeypatch.setenv("REFOLIO_HOME", "/from/env")
    assert config.lookup("REFOLIO_HOME") == ("/from/env", "env")
    monkeypatch.setenv("AI_URL", "http://elsewhere/v1")       # a bare AI_URL belongs to other software
    assert config.lookup("AI_URL") == ("http://localhost:1/v1", "file")
    monkeypatch.setenv("REFOLIO_AI_URL", "http://localhost:2/v1")
    assert config.lookup("AI_URL") == ("http://localhost:2/v1", "env")


def test_no_file_is_no_settings():
    assert config.load() == {} and config.lookup("AI_URL") == (None, None)


def test_warns_when_others_can_read(tmp_path, monkeypatch, capsys):
    if os.name != "posix":
        return
    p = tmp_path / "loose"
    p.write_text("AI_MODEL=m\n", encoding="utf-8")
    p.chmod(0o644)
    monkeypatch.setenv("REFOLIO_CONFIG", str(p))
    assert config.get("AI_MODEL") == "m"
    assert "chmod 600" in capsys.readouterr().err
    q = tmp_path / "tight"
    q.write_text("AI_MODEL=n\n", encoding="utf-8")
    q.chmod(0o600)
    monkeypatch.setenv("REFOLIO_CONFIG", str(q))
    assert config.get("AI_MODEL") == "n" and capsys.readouterr().err == ""
