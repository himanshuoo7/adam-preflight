"""Register ADaM Preflight as an MCP server with an MCP client, in one command.

Desktop apps start MCP servers without the user's shell PATH, so the entry written
here is the absolute path of the Python that has ADaM Preflight installed. Existing
servers in the client's config are kept, and the old file is saved next to it as .bak.

    adam-preflight mcp-install                    # Claude Desktop
    adam-preflight mcp-install --client cursor
    adam-preflight mcp-install --client print     # just show the JSON
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

NAME = "adam-preflight"
CLIENTS = ["claude-desktop", "claude-code", "cursor", "print"]


def server_entry() -> dict:
    return {"command": sys.executable, "args": ["-m", "adam_preflight", "mcp"]}


def config_path(client: str) -> Path:
    home = Path.home()
    if client == "cursor":
        return home / ".cursor" / "mcp.json"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    if sys.platform.startswith("win"):
        return Path(os.environ.get("APPDATA", home / "AppData" / "Roaming")) / "Claude" / "claude_desktop_config.json"
    return home / ".config" / "Claude" / "claude_desktop_config.json"


def write_entry(path: Path) -> str:
    """Add or replace our entry in an mcpServers config; 'added' or 'updated'."""
    cfg: dict = {}
    if path.exists() and path.read_text().strip():
        try:
            cfg = json.loads(path.read_text())
        except json.JSONDecodeError as e:
            raise SystemExit(f"error: {path} is not valid JSON ({e}); fix it or add the entry by hand "
                             "(adam-preflight mcp-install --client print)")
        shutil.copy2(path, path.with_name(path.name + ".bak"))
    servers = cfg.setdefault("mcpServers", {})
    state = "updated" if NAME in servers else "added"
    servers[NAME] = server_entry()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, indent=2) + "\n")
    return state


def install(client: str, out=None) -> int:
    out = out or sys.stdout
    try:
        import mcp  # noqa: F401
    except ImportError:
        print("error: the MCP server needs the mcp package first: pip install 'adam-preflight[mcp]'", file=sys.stderr)
        return 2
    entry = server_entry()
    if client == "print":
        print(json.dumps({"mcpServers": {NAME: entry}}, indent=2), file=out)
        return 0
    if client == "claude-code":
        cmd = ["claude", "mcp", "add", "--scope", "user", NAME, "--", entry["command"], *entry["args"]]
        if not shutil.which("claude"):
            print("Claude Code was not found on PATH. Run this once it is installed:\n  " + " ".join(cmd), file=out)
            return 1
        return subprocess.call(cmd)
    path = config_path(client)
    state = write_entry(path)
    app = "Claude Desktop" if client == "claude-desktop" else "Cursor"
    print(f"{state} '{NAME}' in {path}\nRestart {app}, then ask it to check an ADaM spec or a folder of datasets.", file=out)
    return 0
