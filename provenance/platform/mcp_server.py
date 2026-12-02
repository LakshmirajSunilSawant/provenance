"""MCP integration: Provenance tools exposed over the Model Context Protocol.

Server: `python -m provenance mcp --user <id>` runs a stdio MCP server whose
tools act as that principal. Every tool has a role requirement checked on
each call (per-tool permissions); access filtering and redaction apply as in
the API, so an MCP client can never read more than the principal can.

Client: `MCPToolbox` connects to configured MCP servers (stdio), lists their
tools and calls only allowlisted ones, so the agent can use internal tools
with explicit, per-tool permission.
"""
from __future__ import annotations

import json
import os
import shlex
from dataclasses import asdict
from typing import Any

TOOL_ROLES: dict[str, set[str]] = {
    "ask": {"employee", "owner", "admin", "auditor"},
    "list_conflicts": {"owner", "admin", "auditor"},
    "get_conflict": {"owner", "admin", "auditor"},
    "entity_timeline": {"employee", "owner", "admin", "auditor"},
    "record_decision": {"owner"},
    "query_warehouse": {"admin", "ml", "owner"},
}


def build_server(engine, answerer, user_id: str, sql_agent=None):
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("provenance", log_level="WARNING")
    user = engine.users[user_id]

    def guard(tool: str) -> None:
        if not TOOL_ROLES[tool] & set(user.roles):
            raise PermissionError(f"{user.id} lacks a role for tool '{tool}' (needs one of {sorted(TOOL_ROLES[tool])})")

    @mcp.tool()
    def ask(question: str) -> str:
        """Answer a question from company sources; shows both values when sources disagree."""
        guard("ask")
        a = answerer.ask(question, user)
        return json.dumps({"answer": a.text, "conflict": a.conflict, "conflict_ids": a.conflict_ids,
                           "citations": [{"source": c["source_title"], "span": c["span"]} for c in a.citations[:8]]})

    @mcp.tool()
    def list_conflicts(limit: int = 20) -> str:
        """Open conflicts visible to the principal, highest severity first."""
        guard("list_conflicts")
        rows = []
        for cf in sorted(engine.open_conflicts(), key=lambda c: -c.severity):
            if user.id in cf.owners or {"admin", "auditor"} & set(user.roles):
                v = engine.conflict_view(cf.id, user)
                rows.append({k: v[k] for k in ("id", "entity", "type", "severity", "severity_explanation", "redacted")})
            if len(rows) >= limit:
                break
        return json.dumps(rows)

    @mcp.tool()
    def get_conflict(conflict_id: str) -> str:
        """Both sides of a conflict with spans and scopes (redacted where unreadable)."""
        guard("get_conflict")
        cf = engine.conflicts.get(conflict_id)
        if not cf or not (user.id in cf.owners or {"admin", "auditor"} & set(user.roles)):
            raise PermissionError("not visible")
        return json.dumps(engine.conflict_view(conflict_id, user), default=str)

    @mcp.tool()
    def entity_timeline(entity: str) -> str:
        """All claims about an entity in date order."""
        guard("entity_timeline")
        cands = engine.resolver.candidates(entity, 0.4)
        if not cands:
            return json.dumps([])
        return json.dumps(engine.timeline(cands[0][0], user), default=str)

    @mcp.tool()
    def record_decision(conflict_id: str, action: str, reason: str = "", target_claim: str = "") -> str:
        """Record an owner decision: retire_one_side, update_one_side, scope_clarify, not_a_conflict, defer."""
        guard("record_decision")
        d = engine.decide(conflict_id, user.id, action, reason, target_claim)
        return json.dumps(asdict(d))

    @mcp.tool()
    def query_warehouse(question: str) -> str:
        """Read-only analytics over allowlisted warehouse views."""
        guard("query_warehouse")
        if sql_agent is None:
            raise RuntimeError("warehouse not configured")
        r = sql_agent.answer(question)
        return json.dumps({"sql": r.sql, "columns": r.columns, "rows": r.rows[:50], "summary": r.summary, "error": r.error})

    return mcp


class MCPToolbox:
    """Synchronous MCP client over stdio with a per-tool allowlist."""

    def __init__(self, command: str | list[str], allowed_tools: set[str], env: dict[str, str] | None = None):
        self.argv = shlex.split(command, posix=os.name != "nt") if isinstance(command, str) else list(command)
        self.allowed = set(allowed_tools)
        self.env = {**os.environ, **(env or {})}

    async def _with_session(self, fn):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        params = StdioServerParameters(command=self.argv[0], args=self.argv[1:], env=self.env)
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as session:
                await session.initialize()
                return await fn(session)

    def list_tools(self) -> list[dict]:
        import anyio

        async def go(session):
            res = await session.list_tools()
            return [{"name": t.name, "description": t.description, "allowed": t.name in self.allowed} for t in res.tools]
        return _unwrap(lambda: anyio.run(self._with_session, go))

    def call(self, tool: str, **args: Any) -> Any:
        if tool not in self.allowed:
            raise PermissionError(f"tool '{tool}' is not allowlisted for this agent")
        import anyio

        async def go(session):
            res = await session.call_tool(tool, args)
            text = "".join(getattr(c, "text", "") for c in res.content)
            if res.isError:
                raise RuntimeError(text)
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return text
        return _unwrap(lambda: anyio.run(self._with_session, go))


def _unwrap(fn):
    """Surface the real error instead of anyio's ExceptionGroup wrapper."""
    try:
        return fn()
    except BaseExceptionGroup as eg:  # noqa: F821 (builtin on 3.11+)
        inner = eg
        while isinstance(inner, BaseExceptionGroup) and inner.exceptions:
            inner = inner.exceptions[0]
        raise inner from None
