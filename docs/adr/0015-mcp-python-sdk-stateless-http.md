# 0015. MCP server: the official Python SDK over stateless HTTP

- Status: accepted
- Date: 2026-12-20
- Enforced by: `api/tests/test_mcp_server.py`, `api/tests/library/test_library_mcp.py`
- Source: `docs/ROADMAP.md` (M5); Tony's handoff of 2026-12-20, which allows the dependencies a milestone needs, with an ADR; source and metadata of `mcp` 2.4.0; the [MCP specification](https://modelcontextprotocol.io/specification/2025-11-25) (transports, tools).

Tony can still reverse this on return.

## Context
- `/mcp` has a reserved place and a token rule ([0004](0004-mcp-outside-api-with-own-bearer-token.md)), and tools have a contract ([0014](0014-mcp-tool-contract.md)). Nothing spoke the protocol.
- Every call is one question and one answer. Nothing is pushed to the client and no state is kept between calls.
- The protocol changes: the SDK already serves two generations of it (a handshake up to 2025-11-25, none in 2026-07-28), and clients of both are in use.

## Decision
- Use `mcp`, the official SDK, pinned to 2.4.0 in `api/pyproject.toml`. Only its low-level `Server` and its streamable HTTP transport are used: stateless, with plain JSON answers.
- It adds ten packages to the lockfile: `mcp`, `mcp-types`, `attrs`, `jsonschema`, `jsonschema-specifications`, `pyjwt`, `referencing`, `rpds-py` (MIT), `sse-starlette` (BSD-3-Clause) and `pywin32` (PSF, Windows only). `rpds-py` is the only compiled one in the image; it has CPython 3.12 wheels for Linux on amd64 and arm64.
- `McpMiddleware` (`api/lifeboard/core/mcp_server.py`) owns `/mcp` and everything that looks like it (`/MCP`, `//mcp`, `/mcp/x`). It checks the token before the body is read, then caps the body at 1 MiB and applies the `/api` JSON rules ([0011](0011-json-body-middleware-and-no-5xx-corpus.md)), whatever the `Content-Type`. Only then does SDK code run.
- The SDK's Host and Origin check allows the host of `PUBLIC_URL` and this machine (`localhost`, `127.0.0.1`, `[::1]`), nothing else.
- Tools run on the summary engine ([0006](0006-read-only-summary-engine.md)), with at most `MAX_TOOL_CALLS` calls per plugin at once. More calls wait for a slot, up to the deadline.
- Each call is logged with its tool, outcome, duration and argument names. Argument values are never logged.
- No OAuth, resources, prompts, sampling or write tools.

## Rejected
- Hand-written JSON-RPC: fewer packages, but then both protocol generations, version negotiation and error codes are ours to keep up with. The tests would also need a client we wrote ourselves.
- The SDK's `MCPServer` (decorated functions): it builds schemas from function signatures and words its own errors. Here the contract's models are the schemas, and which errors the agent sees is our rule.
- Mounting the SDK's Starlette app as a route: `/mcp/` and unknown methods would be answered by the router or the SPA before the token check.
- Sessions and event streams: state to keep and expire, for a server that never speaks first.

## Consequences
- Updating `mcp` means running the tests above: they use its client in both protocol modes, over real HTTP.
- The SDK's session manager runs once, so each application startup creates a new one.
- A client that needs OAuth (a hosted connector that cannot send a fixed header) cannot connect. That needs a new decision.
