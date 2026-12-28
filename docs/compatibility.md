# Compatibility and maintenance

This out-of-tree connector targets Python 3.11 through 3.14 and pins
Semantic Kernel 1.47.0 and MCP Python SDK 1.30.0. Verification used macOS arm64
with CPython 3.12.13. Other Python versions have not been exercised.
The reproducible dependency graph is in `uv.lock`.

Reference check on 2026-11-16:

- Semantic Kernel default branch: `main`.
- Semantic Kernel reference and current HEAD: `ff22ec32ed31096c98ad63376d4ecc9aefe0ff38`.
- Desearch MCP read-only reuse reference: `main`, `42bb4ef2312c28976fb295521b6fda20132ef1fc`.
- Adapter base: `main`, `b5c619c528ff8d077120787672c53376b9e39bfe`.

Sources:

- [Semantic Kernel contribution guidelines](https://github.com/microsoft/semantic-kernel/blob/ff22ec32ed31096c98ad63376d4ecc9aefe0ff38/CONTRIBUTING.md)
- [Python TextSearch contract](https://github.com/microsoft/semantic-kernel/blob/ff22ec32ed31096c98ad63376d4ecc9aefe0ff38/python/semantic_kernel/data/text_search.py)
- [Python search sample](https://github.com/microsoft/semantic-kernel/tree/ff22ec32ed31096c98ad63376d4ecc9aefe0ff38/python/samples/concepts/search)
- [Desearch MCP tool and response contract](https://github.com/Desearch-ai/mcp-desearch/blob/42bb4ef2312c28976fb295521b6fda20132ef1fc/server.ts)
- [Desearch remote MCP install instructions](https://github.com/Desearch-ai/mcp-desearch/blob/42bb4ef2312c28976fb295521b6fda20132ef1fc/README.md)

## Search behavior

On 2026-12-28 the remote MCP `tools/list` schema for `search-api` required
`query` (1 to 2000 characters) and offered no `start` offset. The adapter sends
only the trimmed query. The service defaults to 10 results and the adapter
applies `top` locally after validating and deduplicating sources.

Omit `skip` or set it to the integer `0`. A nonzero offset raises `ValueError`
before a request is sent. Semantic Kernel wraps this as `KernelInvokeException`
when invoking the function. Callers that previously incremented `skip` should
remove that pagination loop to avoid requesting the first page again.

The adapter calls only `search-api` using the public remote MCP endpoint and
runtime `x-api-key` authentication. It does not implement search logic, create
a server, change the API, or manage OAuth. The shared MCP server supplies the
tool title and read-only annotation. Response adaptation accepts the MCP tool's
structured content or a single JSON payload alongside plain-text notices.
For `results` entries with a title and HTTPS URL, the adapter joins text from
`highlights` when a snippet or description is unavailable.

Updates to Semantic Kernel's preview TextSearch contract or the remote MCP
response can require a connector update. Run unit tests and the installed-wheel
smoke after a dependency change. HTTP and MCP failures are sanitized, including
authentication, rate limits, disconnects, and timeouts. One search makes one tool
call with no automatic search retries. A new session is initialized and closed
per search; cancellation propagates to the caller.

The remote service is deployed independently of this package. A source reference
does not assert that the hosted service runs that exact commit. Runtime smoke is
required separately.

Disable by removing the `desearch` plugin from the Kernel, removing the package,
and removing its environment key. This connector writes no configuration or
remote resources, so rollback is reinstalling the previous approved wheel and
restarting the host. Never log keys or enable HTTP wire logging with credentials.

Maintenance and scope review: Desearch Integrations. QA: independent package
installation and `examples/live_smoke.py`; report issues in the adapter repository.
This repository's draft PR is the review unit. No release or registry publication
is part of this build.
