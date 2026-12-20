"""mcp-install: the client's config gains our entry and keeps everything else."""
import json
import sys

import pytest

pytest.importorskip("mcp")

from adam_preflight import mcp_install  # noqa: E402


def test_adds_entry_and_keeps_other_servers(tmp_path, monkeypatch):
    cfg = tmp_path / "claude_desktop_config.json"
    cfg.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}, "theme": "dark"}))
    monkeypatch.setattr(mcp_install, "config_path", lambda client: cfg)
    assert mcp_install.install("claude-desktop") == 0
    out = json.loads(cfg.read_text())
    assert out["theme"] == "dark" and out["mcpServers"]["other"] == {"command": "x"}
    assert out["mcpServers"]["adam-preflight"] == {"command": sys.executable, "args": ["-m", "adam_preflight", "mcp"]}
    assert json.loads((tmp_path / "claude_desktop_config.json.bak").read_text())["theme"] == "dark"
    assert mcp_install.write_entry(cfg) == "updated"


def test_creates_missing_config(tmp_path, monkeypatch):
    cfg = tmp_path / "Claude" / "claude_desktop_config.json"
    monkeypatch.setattr(mcp_install, "config_path", lambda client: cfg)
    assert mcp_install.install("cursor") == 0
    assert "adam-preflight" in json.loads(cfg.read_text())["mcpServers"]


def test_refuses_to_overwrite_broken_json(tmp_path, monkeypatch):
    cfg = tmp_path / "c.json"
    cfg.write_text("{not json")
    monkeypatch.setattr(mcp_install, "config_path", lambda client: cfg)
    with pytest.raises(SystemExit):
        mcp_install.install("claude-desktop")
    assert cfg.read_text() == "{not json"


def test_print(capsys):
    assert mcp_install.install("print") == 0
    assert json.loads(capsys.readouterr().out)["mcpServers"]["adam-preflight"]["args"][-1] == "mcp"
