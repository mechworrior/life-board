# 0014. MCP tool contract: typed, namespaced, read-only

- Status: accepted
- Date: 2026-12-20
- Enforced by: `validate_plugins` (`api/lifeboard/core/registry.py`), tested in `api/tests/test_registry.py`. The read-only session, deadline, result check and error reporting: `api/tests/test_mcp_server.py`.
- Source: Phase 5 of the [agent-first plan](../research/agent-first/plan.md) ("Document the `McpTool` handler signature"); `docs/ROADMAP.md` (Agent invariants: tools are read-only until write tools are approved).

This changes the plugin contract (`api/lifeboard/core/plugin.py`). Tony's handoff of 2026-12-20 allows contract changes a milestone needs, with an ADR; he can still reverse it on return.

## Context
- `McpTool` was a placeholder with `handler: Callable[..., Awaitable[Any]]`. Nothing said what a handler gets, what it returns or which errors the agent may see.
- Library already ships two tools, and M5 will serve every plugin's tools from one server.

## Decision
- A handler is `async def handler(ctx: Ctx, args: In) -> Out`. `McpTool` carries both models (`input_model`, `output_model`), so the server can publish both schemas and check both sides.
- A tool is named `<plugin id>_<snake_case>`, at most 64 characters, for example `library_check_owned`. Claude's clients accept only `^[a-zA-Z0-9_-]{1,64}$` as a tool name ([tool use docs](https://platform.claude.com/docs/en/agents-and-tools/tool-use/define-tools)). Plugin ids have no underscore, so names never clash between plugins.
- Startup refuses a tool with a bad or duplicate name, an empty description, a model that is not a pydantic model or has no JSON schema whose root is an object (MCP requires one; input is checked in validation mode, output in serialization mode), or a handler that is not `async def`.
- Tools are read-only. `Ctx.session` is the same kind of write-refusing session `summary()` gets ([0006](0006-read-only-summary-engine.md)).
- A handler raises `ToolInputError` when the caller can fix the call; its message is shown to the caller. Any other exception is logged and reported without its message. It subclasses `ValueError`.

## Rejected
- The dotted name `<plugin id>.<snake_case>`: Claude's clients refuse a `.` in a tool name.
- Keeping `Any`: a wrong return type would surface only when the agent calls the tool.
- Showing the message of every `ValueError`: pydantic and library code raise it too, with input or internals in the text.
- Core adding the prefix to a short name: the full name would not be greppable in the plugin.

## Consequences
- The MCP server ([0015](0015-mcp-python-sdk-stateless-http.md)) opens the read-only session, sets a deadline, validates the result against `output_model` and tests that a write is refused.
- Write tools need a new decision and a new contract.
