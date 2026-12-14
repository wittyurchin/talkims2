"""Horilla HR (deploy/horilla): signing in as an employee, and its MCP server as them.

Every employee is a Horilla user named after their code (ACM-002 -> acm-002), with the demo
password (deploy/horilla/seed.py). The worker signs in as the employee it is speaking with
and sends that token with each MCP tool call (horilla-mcp's delegated mode), so every
caller, in every call at once, sees their own leave.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

import aiohttp
from livekit.agents import ToolError, mcp

from talkims.platform.config import get_horilla_settings

TOKEN_META = "horilla-mcp/access-token"  # horilla-mcp's _meta keys for "run as this user"
EMPLOYEE_META = "horilla-mcp/employee"
TOKEN_SECONDS = 50 * 60  # Horilla's access tokens live 60 minutes

_tokens: dict[str, tuple[float, str, dict]] = {}  # code -> (good until, token, employee)


async def sign_in(code: str) -> tuple[str, dict]:
    """A Horilla access token for this employee, and Horilla's record of them."""
    if (hit := _tokens.get(code)) and hit[0] > time.time():
        return hit[1], hit[2]
    s = get_horilla_settings()
    login = {"username": code.lower(), "password": s.horilla_password.get_secret_value()}
    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as http:
        async with http.post(f"{s.horilla_url}/api/auth/login/", json=login) as r:
            if r.status != 200:
                raise ToolError(f"This employee ({code}) has no account in the HR system.")
            body = await r.json()
    _tokens[code] = (time.time() + TOKEN_SECONDS, body["access"], body["employee"])
    return body["access"], body["employee"]


async def rest(code: str, method: str, path: str) -> Any:
    """Horilla's REST API as this employee (for what horilla-mcp has no tool for)."""
    token, _ = await sign_in(code)
    url = f"{get_horilla_settings().horilla_url}{path}"
    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as http:
        async with http.request(method, url, headers={"Authorization": f"Bearer {token}"}) as r:
            if r.status != 200:
                raise ToolError("The HR system could not answer right now.")
            return await r.json()


class HorillaMCP(mcp.MCPServerHTTP):
    """horilla-mcp, each tool call made as the employee whose code `who()` gives now."""

    def __init__(self, who: Callable[[], str | None], **kwargs) -> None:
        s = get_horilla_settings()
        token = s.horilla_mcp_token.get_secret_value()
        super().__init__(
            url=s.horilla_mcp_url, headers={"Authorization": f"Bearer {token}"}, **kwargs
        )
        self._who = who

    async def _call_tool(self, name, arguments, *, progress_callback=None):
        code = self._who()
        if code is None:
            raise ToolError("You don't know who you are speaking with: ask their name and PIN.")
        token, employee = await sign_in(code)
        meta = {TOKEN_META: token, EMPLOYEE_META: employee}
        assert self._client is not None
        return await self._client.call_tool(
            name, arguments, progress_callback=progress_callback, meta=meta
        )

    async def call(self, name: str, arguments: dict) -> Any:
        """Call any of the server's tools from code, even one the LLM doesn't see (e.g.
        apply_leave, gated by a PIN). Its result as JSON; a ToolError if it failed."""
        result = await self._call_tool(name, arguments)
        text = "".join(getattr(c, "text", "") for c in result.content)
        if result.is_error:
            raise ToolError(text or f"{name} failed.")
        data = json.loads(text)
        return data.get("results", data) if isinstance(data, dict) else data
