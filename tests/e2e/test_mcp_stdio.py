import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from soko_pulse import db
from tests.support import mcp_client_env, seed_basic

REPO_ROOT = Path(__file__).resolve().parents[2]


def _seed(path):
    conn = db.connect(str(path))
    seed_basic(conn)
    conn.close()


async def _exercise(db_path):
    env = mcp_client_env(db_path)
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "soko_pulse.mcp_server"],
        cwd=str(REPO_ROOT),
        env=env,
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = {t.name for t in tools.tools}
            assert "list_stocks" in names
            assert "share_math" in names
            assert not any("refresh" in n or "write" in n or "update" in n
                           for n in names)

            listing = await session.call_tool("list_stocks", {})
            text = "".join(c.text for c in listing.content if c.type == "text")
            assert "CRDB" in text and "2,820" in text

            math = await session.call_tool(
                "share_math", {"ticker": "crdb", "shares": 200})
            text = "".join(c.text for c in math.content if c.type == "text")
            out = json.loads(text)
            assert out["all_in_cost_tzs"] == 568512.0
            assert out["breakeven_sell_price"] == 2865.48

            prompts = await session.list_prompts()
            assert "investment_review" in {p.name for p in prompts.prompts}


def test_mcp_stdio_protocol_e2e(tmp_path):
    db_path = tmp_path / "dse.db"
    _seed(db_path)
    asyncio.run(asyncio.wait_for(_exercise(db_path), timeout=60))
