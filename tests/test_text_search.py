import asyncio
import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import httpx
import pytest
from mcp.types import CallToolResult, TextContent
from semantic_kernel import Kernel
from semantic_kernel.data.text_search import TextSearch, TextSearchResult
from semantic_kernel.exceptions import KernelInvokeException
from semantic_kernel.functions import KernelArguments

from desearch_semantic_kernel import DesearchSearchError, DesearchTextSearch
from desearch_semantic_kernel.text_search import MCP_URL, _parse_response


def response(body=None, *, error=False):
    if body is None:
        body = {"data": [{"title": "Docs", "link": "https://desearch.ai", "snippet": "Search"}]}
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(body))], isError=error)


@pytest.fixture
def search(monkeypatch):
    adapter = DesearchTextSearch("test-runtime-secret")
    monkeypatch.setattr(adapter, "_call_tool", AsyncMock(return_value=response()))
    return adapter


@pytest.mark.parametrize("output_type", [str, TextSearchResult, "Any"])
async def test_text_search_contract_and_mapping(search, output_type):
    assert isinstance(search, TextSearch)
    result = await search.search(" docs ", output_type=output_type, top=1, skip=0)
    rows = [row async for row in result.results]
    assert len(rows) == 1
    search._call_tool.assert_awaited_once_with("docs")
    assert result.total_count is None
    if output_type is TextSearchResult:
        assert rows[0] == TextSearchResult(name="Docs", value="Search", link="https://desearch.ai")
    elif output_type is str:
        assert rows == ["Docs\nSearch\nhttps://desearch.ai"]
    else:
        assert rows == [{"title": "Docs", "snippet": "Search", "link": "https://desearch.ai"}]


async def test_real_kernel_function_invocation(search):
    kernel = Kernel()
    kernel.add_function(
        plugin_name="desearch",
        function=search.create_search_function(output_type="TextSearchResult"),
    )
    result = await kernel.invoke(
        plugin_name="desearch",
        function_name="search",
        arguments=KernelArguments(query="docs", top=1),
    )
    assert json.loads(result.value[0])["link"] == "https://desearch.ai"


@pytest.mark.parametrize("query", ["", "  ", None, 123, "x" * 2001])
async def test_bad_query_never_calls_network(search, query):
    with pytest.raises(ValueError):
        await search.search(query)
    search._call_tool.assert_not_called()


@pytest.mark.parametrize(
    "options",
    [
        {"top": 0},
        {"top": 11},
        {"top": True},
        {"top": "2"},
        {"skip": -1},
        {"skip": 1},
        {"skip": 1000},
        {"skip": False},
        {"skip": True},
        {"filter": "site:example.com"},
        {"include_total_count": True},
        {"unknown": "value"},
        {"output_type": int},
    ],
)
async def test_bad_options_never_call_network(search, options):
    with pytest.raises(ValueError):
        await search.search("docs", **options)
    search._call_tool.assert_not_called()


@pytest.mark.parametrize("key", ["", " ", "abc\nsecret", "abc secret"])
def test_missing_or_malformed_key(monkeypatch, key):
    monkeypatch.delenv("DESEARCH_API_KEY", raising=False)
    with pytest.raises(ValueError, match="DESEARCH_API_KEY"):
        DesearchTextSearch()
    with pytest.raises(ValueError, match="DESEARCH_API_KEY"):
        DesearchTextSearch(key)


def test_environment_key_and_repr(monkeypatch):
    monkeypatch.setenv("DESEARCH_API_KEY", "runtime-secret-sentinel")
    adapter = DesearchTextSearch()
    assert "runtime-secret-sentinel" not in repr(adapter)
    assert "runtime-secret-sentinel" not in repr(adapter.__dict__)
    with pytest.raises(ValueError):
        DesearchTextSearch("")  # Explicit empty key does not fall back to environment.


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf"), True, "60"])
def test_invalid_timeout(timeout):
    with pytest.raises(ValueError):
        DesearchTextSearch("test", timeout=timeout)


@pytest.mark.parametrize(
    "container", ["data", "organic", "results", "search_results", "items", "search"]
)
def test_response_envelopes(container):
    rows = [{"title": "Docs", "link": "https://desearch.ai"}]
    assert _parse_response(response({container: rows}))[0]["title"] == "Docs"
    assert _parse_response(response(rows))[0]["snippet"] == ""


def test_search_api_results_with_trailing_notice():
    row = {"title": "Docs", "url": "https://example.com", "highlights": ["First", "Second"]}
    result = response({"results": [row]})
    result.content.append(TextContent(type="text", text="Service notice"))
    assert _parse_response(result) == [
        {"title": "Docs", "link": "https://example.com", "snippet": "First Second"}
    ]


def test_structured_search_api_highlights():
    row = {"title": "Docs", "url": "https://example.com", "highlights": [None, "Passage"]}
    result = CallToolResult(content=[], structuredContent={"results": [row]})
    assert _parse_response(result)[0]["snippet"] == "Passage"


def test_structured_response_and_untrusted_rows():
    rows = [
        {"name": " Docs ", "url": "https://desearch.ai", "description": "search"},
        {"title": "Duplicate", "link": "https://desearch.ai"},
        {"title": "Bad", "link": "javascript:alert(1)"},
        {"title": "Bad", "link": "http://example.com"},
        {"title": "Bad", "link": "https://u:p@example.com"},
        {"title": "Bad", "link": "https://["},
        {"title": "Bad", "link": "https:///relative"},
        {"title": "", "link": "https://example.com"},
        {"title": "Bad", "link": "https://example.com", "snippet": {}},
        None,
    ]
    result = CallToolResult(content=[], structuredContent={"data": rows})
    assert _parse_response(result) == [
        {"title": "Docs", "link": "https://desearch.ai", "snippet": "search"}
    ]
    assert _parse_response(response({"data": []})) == []


@pytest.mark.parametrize(
    "result",
    [
        response({"error": "secret-sentinel"}),
        response(error=True),
        CallToolResult(content=[TextContent(type="text", text="secret-sentinel")]),
        CallToolResult(content=[]),
        CallToolResult(content=[TextContent(type="text", text="[]")] * 2),
    ],
)
def test_malformed_and_error_responses_are_sanitized(result):
    with pytest.raises(DesearchSearchError) as exc:
        _parse_response(result)
    assert "secret-sentinel" not in str(exc.value)
    assert exc.value.__suppress_context__ or result.isError


async def test_top_caps_results(search):
    search._call_tool.return_value = response(
        [{"title": str(i), "link": f"https://example.com/{i}"} for i in range(10)]
    )
    result = await search.search("docs", top=3)
    assert len([row async for row in result.results]) == 3


async def test_accepted_boundary_values(search):
    await search.search("x" * 2000, top=10)
    search._call_tool.assert_awaited_once_with("x" * 2000)


@pytest.mark.parametrize("options", [{"skip": 10}, {"skip": -1}, {"skip": 10, "top": 0}])
async def test_kernel_rejects_nonzero_skip_before_network(search, caplog, options):
    kernel = Kernel()
    kernel.add_function(plugin_name="desearch", function=search.create_search_function())
    with pytest.raises(KernelInvokeException):
        await kernel.invoke(
            plugin_name="desearch",
            function_name="search",
            arguments=KernelArguments(query="docs", **options),
        )
    search._call_tool.assert_not_called()
    assert "skip must be 0" in caplog.text


async def test_kernel_rejects_unsupported_top_before_network(search, caplog):
    kernel = Kernel()
    kernel.add_function(plugin_name="desearch", function=search.create_search_function())
    with pytest.raises(KernelInvokeException):
        await kernel.invoke(
            plugin_name="desearch",
            function_name="search",
            arguments=KernelArguments(query="docs", top=11),
        )
    search._call_tool.assert_not_called()
    assert "top must be an integer from 1 to 10" in caplog.text
    assert "test-runtime-secret" not in caplog.text


async def test_transport_uses_runtime_header_and_closes(monkeypatch):
    events = []
    session = AsyncMock()
    session.call_tool.return_value = response()

    @asynccontextmanager
    async def transport(url, *, http_client):
        assert url == MCP_URL
        assert http_client.headers["x-api-key"] == "runtime-secret-sentinel"
        assert not http_client.follow_redirects
        events.append("open")
        try:
            yield ("read", "write", None)
        finally:
            events.append("closed")

    @asynccontextmanager
    async def make_session(read, write):
        assert (read, write) == ("read", "write")
        yield session

    monkeypatch.setattr("desearch_semantic_kernel.text_search.streamable_http_client", transport)
    monkeypatch.setattr("desearch_semantic_kernel.text_search.ClientSession", make_session)
    await DesearchTextSearch("runtime-secret-sentinel").search(" docs ")
    session.initialize.assert_awaited_once()
    session.call_tool.assert_awaited_once_with("search-api", {"query": "docs"})
    assert events == ["open", "closed"]


@pytest.mark.parametrize("failure", ["unauthorized", "rate_limit", "timeout", "disconnect"])
async def test_transport_failures_are_sanitized_without_retry(monkeypatch, caplog, failure):
    calls = []

    @asynccontextmanager
    async def transport(*args, **kwargs):
        calls.append(1)
        if failure == "timeout":
            await asyncio.sleep(1)
        elif failure == "disconnect":
            raise httpx.ConnectError("runtime-secret-sentinel")
        else:
            status = 401 if failure == "unauthorized" else 429
            raise httpx.HTTPStatusError(
                "runtime-secret-sentinel",
                request=httpx.Request("POST", MCP_URL),
                response=httpx.Response(status),
            )
        yield

    monkeypatch.setattr("desearch_semantic_kernel.text_search.streamable_http_client", transport)
    adapter = DesearchTextSearch("runtime-secret-sentinel", timeout=0.02)
    with pytest.raises(DesearchSearchError) as exc:
        await adapter.search("docs")
    assert "runtime-secret-sentinel" not in str(exc.value) + caplog.text
    assert exc.value.__suppress_context__
    assert len(calls) == 1


async def test_cancellation_propagates(monkeypatch):
    @asynccontextmanager
    async def transport(*args, **kwargs):
        raise asyncio.CancelledError
        yield

    monkeypatch.setattr("desearch_semantic_kernel.text_search.streamable_http_client", transport)
    with pytest.raises(asyncio.CancelledError):
        await DesearchTextSearch("test").search("docs")
