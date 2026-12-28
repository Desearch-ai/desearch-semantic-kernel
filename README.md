# Desearch for Semantic Kernel

A Python TextSearch connector that searches the web through the existing
[Desearch MCP service](https://github.com/Desearch-ai/mcp-desearch) and returns
titles, snippets, and HTTPS sources to Semantic Kernel functions.

## Install from source

Requires Python 3.11 through 3.14. This package has not been published to a registry.
Run this command from the repository root.

```sh
python -m pip install .
```

Supply `DESEARCH_API_KEY` through your runtime's secret manager or environment.
The adapter does not read `.env` files, write keys to disk, or log them.
Requests use `x-api-key` with `https://mcp.desearch.ai/mcp`.

## Add a search function

```python
import asyncio
import json

from semantic_kernel import Kernel
from semantic_kernel.functions import KernelArguments
from desearch_semantic_kernel import DesearchTextSearch


async def main():
    search = DesearchTextSearch()  # Reads DESEARCH_API_KEY at runtime.
    kernel = Kernel()
    kernel.add_function(
        plugin_name="desearch",
        function=search.create_search_function(output_type="TextSearchResult", top=3),
    )
    result = await kernel.invoke(
        plugin_name="desearch",
        function_name="search",
        arguments=KernelArguments(query="Semantic Kernel Python documentation", top=3),
    )
    for item in result.value:
        source = json.loads(item)
        print(source["name"], source["link"])


asyncio.run(main())
```

Kernel invocation needs no language model credential. The same search function
can be used in a prompt or function-calling host configured by the application.
Search content is untrusted external data; applications should keep it separate
from system instructions.

## Options and results

The limits below reflect the [compatibility check](docs/compatibility.md).

- `query`: nonblank text, at most 2000 characters.
- `top`: 1 to 10, default 5. Caps results from one upstream page locally.
- `skip`: omit it or pass `0`. The MCP `search-api` tool has no offset. A nonzero
  value raises an error before network access.
- `timeout`: positive finite seconds, default 60, for the entire search lifecycle.
- `output_type`: `str` includes title, snippet, and source URL; `TextSearchResult`
  maps to `name`, `value`, `link`; `"Any"` returns normalized dictionaries with
  `title`, `snippet`, `link`.

Only named results with valid HTTPS links are returned. Duplicate URLs and invalid
rows are discarded. Empty result sets are valid. Fewer than `top` results may be
returned. Filters, total counts, extra options, and unsupported output types are
rejected. `total_count` is always unset. Missing credentials fail before network
access. Transport, tool, and malformed-response failures raise a sanitized
`DesearchSearchError`. Search calls are not retried automatically.

The inherited Semantic Kernel `create_search_function` validates its own invocation
options and may retain configured defaults for invalid overrides. Use the connector's
`search` method for strict direct option validation. Do not enable HTTP wire logging
in a host carrying credentials.

## Development and verification

```sh
uv sync --locked --python 3.12
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv build
uv run python examples/live_smoke.py
```

The smoke uses a runtime `DESEARCH_API_KEY`, runs two distinct searches through
`Kernel.invoke`, and verifies omitted and invalid credential rejection. For
independent installed-package QA, install the built wheel in a fresh virtual
environment and run that script with its Python interpreter.

See [compatibility and maintenance](docs/compatibility.md) for pinned references,
supported QA environment, failure handling, and removal instructions.
