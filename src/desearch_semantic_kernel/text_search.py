"""Thin TextSearch adapter over the existing remote Desearch MCP tool."""

import asyncio
import json
import math
import os
from collections.abc import AsyncIterator
from functools import wraps
from typing import Any, Literal, cast
from urllib.parse import urlsplit

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, TextContent
from pydantic import SecretStr
from semantic_kernel.data.text_search import KernelSearchResults, TextSearch, TextSearchResult
from semantic_kernel.exceptions import TextSearchException
from semantic_kernel.functions import KernelFunctionFromMethod

MCP_URL = "https://mcp.desearch.ai/mcp"


class DesearchSearchError(TextSearchException):
    """A sanitized transport, authentication, tool, or response failure."""


def _validate_skip(skip: int) -> None:
    if type(skip) is not int or skip != 0:
        raise ValueError("skip must be 0 because search-api does not support offsets.")


def _parse_response(result: CallToolResult) -> list[dict[str, str]]:
    if result.isError:
        raise DesearchSearchError("Desearch search rejected; check credentials and service status.")
    try:
        if result.structuredContent is not None:
            body = result.structuredContent
        else:
            # search-api may include a plain-text notice alongside the JSON result.
            bodies = []
            for block in result.content:
                if isinstance(block, TextContent):
                    try:
                        bodies.append(json.loads(block.text))
                    except json.JSONDecodeError:
                        continue
            if len(bodies) != 1:
                raise ValueError
            body = bodies[0]
        rows = body if isinstance(body, list) else None
        if isinstance(body, dict):
            for key in ("data", "organic", "results", "search_results", "items", "search"):
                if isinstance(body.get(key), list):
                    rows = body[key]
                    break
        if rows is None:
            raise ValueError
        parsed = []
        seen = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            title = row.get("title") or row.get("name")
            link = row.get("link") or row.get("url") or row.get("href")
            snippet = row.get("snippet", row.get("description", ""))
            if snippet is None:
                snippet = ""
            if snippet == "" and isinstance(row.get("highlights"), list):
                snippet = " ".join(part for part in row["highlights"] if isinstance(part, str))
            if not isinstance(title, str) or not title.strip() or not isinstance(link, str):
                continue
            try:
                url = urlsplit(link)
                valid = (
                    url.scheme == "https"
                    and url.hostname
                    and url.username is None
                    and url.password is None
                    and not any(c.isspace() or ord(c) < 32 for c in link)
                )
            except ValueError:
                valid = False
            if not valid or link in seen or not isinstance(snippet, str):
                continue
            seen.add(link)
            parsed.append({"title": title.strip(), "link": link, "snippet": snippet})
        return parsed
    except (ValueError, TypeError, KeyError):
        raise DesearchSearchError("Desearch returned an unsupported search response.") from None


class DesearchTextSearch(TextSearch):
    """Search Desearch through MCP and register with Kernel.create_search_function.

    Credentials are read only from the constructor or DESEARCH_API_KEY environment
    variable and retained as SecretStr in memory. There is no .env loading, logging,
    credential serialization, endpoint override, or automatic search retry.
    """

    def __init__(self, api_key: str | None = None, *, timeout: float = 60.0) -> None:
        key = os.environ.get("DESEARCH_API_KEY") if api_key is None else api_key
        if not isinstance(key, str) or not key.strip() or any(c.isspace() for c in key):
            raise ValueError("Set a nonempty DESEARCH_API_KEY at runtime.")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise ValueError("timeout must be a finite positive number of seconds.")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be a finite positive number of seconds.")
        self._api_key = SecretStr(key)
        self._timeout = timeout

    @wraps(TextSearch.create_search_function)
    def create_search_function(self, *args: Any, **kwargs: Any) -> KernelFunctionFromMethod:
        function = cast(KernelFunctionFromMethod, super().create_search_function(*args, **kwargs))
        method = function.method

        @wraps(method)
        async def checked_search(**arguments: Any) -> list[str]:
            # Semantic Kernel discards all overrides if any option fails validation.
            _validate_skip(arguments.get("skip", 0))
            return await method(**arguments)

        function.method = checked_search
        return function

    async def _call_tool(self, query: str) -> CallToolResult:
        # All contexts close in the calling task; cancellation propagates to the caller.
        try:
            async with asyncio.timeout(self._timeout):
                async with httpx.AsyncClient(
                    headers={"x-api-key": self._api_key.get_secret_value()},
                    timeout=httpx.Timeout(self._timeout),
                    follow_redirects=False,
                    trust_env=False,
                ) as client:
                    async with streamable_http_client(MCP_URL, http_client=client) as streams:
                        async with ClientSession(streams[0], streams[1]) as session:
                            await session.initialize()
                            return await session.call_tool("search-api", {"query": query})
        except Exception:
            # SDK failures may contain remote response bodies. Never expose or chain them.
            raise DesearchSearchError(
                "Desearch MCP request failed; check credentials, connection, and service status."
            ) from None

    async def search(
        self,
        query: str,
        output_type: type | Literal["Any"] = str,
        *,
        top: int = 5,
        skip: int = 0,
        filter: Any = None,
        include_total_count: bool = False,
        **kwargs: Any,
    ) -> KernelSearchResults:
        """Return up to ten HTTPS sources from one MCP search-api response.

        Only skip=0 is supported. top caps the results locally.
        Filtering and total counts are unsupported and rejected before network access.
        """
        if not isinstance(query, str) or not query.strip() or len(query) > 2000:
            raise ValueError("query must contain 1 to 2000 characters and non-whitespace text.")
        if type(top) is not int or not 1 <= top <= 10:
            raise ValueError("top must be an integer from 1 to 10.")
        _validate_skip(skip)
        if filter is not None or include_total_count or kwargs:
            raise ValueError("Filters, total counts, and extra search options are unsupported.")
        if output_type not in (str, TextSearchResult, "Any"):
            raise ValueError("output_type must be str, TextSearchResult, or 'Any'.")
        rows = _parse_response(await self._call_tool(query.strip()))[:top]

        async def results() -> AsyncIterator[Any]:
            for row in rows:
                if output_type is TextSearchResult:
                    yield TextSearchResult(
                        name=row["title"], value=row["snippet"], link=row["link"]
                    )
                elif output_type is str:
                    yield f"{row['title']}\n{row['snippet']}\n{row['link']}"
                else:
                    yield row.copy()

        return KernelSearchResults(results=results(), metadata={"source": "desearch-mcp"})
