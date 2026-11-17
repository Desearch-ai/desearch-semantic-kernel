"""Run installed-package searches via real Semantic Kernel function invocation."""

import asyncio
import json
import logging
import os
from importlib.metadata import version

from semantic_kernel import Kernel
from semantic_kernel.functions import KernelArguments

from desearch_semantic_kernel import DesearchTextSearch


async def invoke(search, query):
    kernel = Kernel()
    kernel.add_function(
        plugin_name="desearch",
        function=search.create_search_function(output_type="TextSearchResult", top=3),
    )
    result = await kernel.invoke(
        plugin_name="desearch",
        function_name="search",
        arguments=KernelArguments(query=query, top=3),
    )
    return [json.loads(row) for row in result.value]


async def main():
    # Keep third-party loggers at their default levels. Exceptions from the adapter are sanitized.
    print(json.dumps({"semantic-kernel": version("semantic-kernel"), "mcp": version("mcp")}))
    for query in ("Semantic Kernel Python TextSearch documentation", "NASA Artemis mission news"):
        rows = await invoke(DesearchTextSearch(), query)
        assert rows and all(row["name"] and row["link"].startswith("https://") for row in rows)
        print(
            json.dumps(
                {
                    "query": query,
                    "count": len(rows),
                    "sources": [{"title": row["name"], "link": row["link"]} for row in rows],
                }
            )
        )
    runtime_key = os.environ.pop("DESEARCH_API_KEY")
    try:
        for kwargs in ({}, {"api_key": ""}):
            try:
                DesearchTextSearch(**kwargs)
            except ValueError:
                print("omitted/empty key: rejected before network")
            else:
                raise AssertionError("Missing or empty key accepted")
    finally:
        os.environ["DESEARCH_API_KEY"] = runtime_key
    try:
        await invoke(DesearchTextSearch(api_key="invalid-t661-qa-key"), "Semantic Kernel docs")
    except Exception as exc:
        messages = []
        cause = exc
        while cause is not None:
            messages.append(str(cause))
            cause = cause.__cause__
        assert "invalid-t661-qa-key" not in " ".join(messages)
        assert any("Desearch search rejected" in msg for msg in messages), (
            "Expected remote tool rejection"
        )
        print("invalid key: rejected through Kernel invocation; sanitized error")
    else:
        raise AssertionError("Invalid key accepted")


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(main())
