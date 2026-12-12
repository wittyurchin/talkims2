"""InvenTree, the inventory system: its REST API.

The inventory agent reads stock through InvenTree's MCP plugin and writes (a material
request = a purchase order) through rest(). The demo company in it: inventree_seed.py.
"""

from __future__ import annotations

import aiohttp

from talkims.platform.config import get_inventree_settings


def auth_header() -> dict[str, str]:
    s = get_inventree_settings()
    login = aiohttp.encode_basic_auth(s.inventree_user, s.inventree_password.get_secret_value())
    return {"Authorization": login}


async def rest(method: str, path: str, **kwargs) -> dict | list:
    """One InvenTree REST call (path like "/api/part/"); raises on an error status."""
    url = f"{get_inventree_settings().inventree_url}{path}"
    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(headers=auth_header(), timeout=timeout) as http:
        async with http.request(method, url, **kwargs) as r:
            body = await r.json(content_type=None)
            if r.status >= 400:
                raise RuntimeError(f"InvenTree {method} {path} answered {r.status}: {body}")
            return body
