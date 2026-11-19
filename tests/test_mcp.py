"""The MCP server over stdio, driven by an MCP client."""
import json
import sys

import pytest

mcp = pytest.importorskip("mcp")

from conftest import EXT  # noqa: E402


@pytest.mark.anyio
async def test_mcp_tools_over_stdio(tmp_path, monkeypatch):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    params = StdioServerParameters(command=sys.executable, args=["-m", "adam_preflight", "mcp"],
                                   env={"ADAM_PREFLIGHT_HOME": str(tmp_path / "home"), "PATH": "/usr/bin:/bin"})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = {t.name for t in (await session.list_tools()).tools}
            assert {"validate", "setup_status", "explain_rule", "fetch_ct"} <= tools
            res = await session.call_tool("validate", {"path": str(EXT / "ADaM_define_CDISC_pilot3.xml"), "ig": "1.1",
                                                       "report_path": str(tmp_path / "r.json")})
            out = res.structured_content or json.loads(res.content[0].text)
            out = out.get("result", out)
            assert out["adamig"] == "1.1" and out["spec_declares"] == "1.1"
            assert any(f["rule"] == "DEF-73" for f in out["findings"])
            assert (tmp_path / "r.json").exists()
            bad = await session.call_tool("validate", {"path": str(EXT / "ADaM_define_CDISC_pilot3.xml"), "ig": "2.0"})
            assert bad.is_error  # unknown version: refused, not guessed
            ex = await session.call_tool("explain_rule", {"rule_id": "DEF-73"})
            assert "Define-XML" in ex.content[0].text


@pytest.fixture
def anyio_backend():
    return "asyncio"
