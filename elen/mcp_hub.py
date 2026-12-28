"""MCP (Model Context Protocol): the one way the brain reaches tools.

Two kinds of server, one kind of call:

  built-in   Every Elen plugin becomes an MCP server inside the daemon (no extra process).
  external   Any MCP server from [mcp.servers.<name>], over stdio or Streamable HTTP.

The guard is not part of MCP. It stays in Elen.execute_tool(), in front of every call, so an
external server cannot skip the approval dialog. External servers are not trusted:
  - a tool needs approval ("write") until the config says otherwise
  - what a server says about its own tools can raise the risk, but lowers it only with
    trust_annotations = true
  - results count as outside content (prompt-injection guard)

[mcp.servers.github]
command = "npx"                       # stdio server ...
args = ["-y", "some-mcp-server"]
env = { TOKEN = "env:GITHUB_TOKEN" }  # values can be env: / cmd: / file: secrets
# url = "https://example.com/mcp"     # ... or a remote server
# token = "env:EXAMPLE_TOKEN"         # sent as "Authorization: Bearer ..."
read_tools = ["get_*", "list_*"]      # run without asking
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
from contextlib import asynccontextmanager
from dataclasses import replace
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, Callable

import mcp_types as types
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from mcp.client.streamable_http import streamable_http_client
from mcp.server import Server
from mcp.shared._httpx_utils import create_mcp_http_client

from . import __version__
from .plugins import Plugin, ToolResult, ToolSpec
from .secrets import resolve_secret

log = logging.getLogger("elen.mcp")

VISUAL_META = "elen/visual"
SUMMARY_META = "elen/summary"
CONNECT_TIMEOUT = 120  # the first start of a uvx / npx server downloads it
HEALTH_SECONDS = 60
MAX_RESULT_CHARS = 30000
# Arguments that usually hold other people's addresses: the guard checks them.
RECIPIENT_NAMES = {"to", "cc", "bcc", "recipient", "recipients", "attendees"}


class ToolError(RuntimeError):
    """A tool ran and reported an error."""


# ----- built-in plugins as MCP servers -----------------------------------
def plugin_server(plugin: Plugin) -> Server:
    """An MCP server that offers the tools of one Elen plugin."""
    specs = {s.name: s for s in plugin.tools()}

    async def list_tools(ctx, params) -> types.ListToolsResult:
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=s.name,
                    title=s.title,
                    description=s.description,
                    input_schema=s.parameters,
                    annotations=types.ToolAnnotations(
                        read_only_hint=s.risk == "read", destructive_hint=s.risk == "dangerous"
                    ),
                )
                for s in specs.values()
            ]
        )

    async def call_tool(ctx, params) -> types.CallToolResult:
        spec = specs.get(params.name)
        try:
            if spec is None:
                raise ValueError(f"unknown tool {params.name}")
            result = await spec.func(**(params.arguments or {}))
        except Exception as e:  # noqa: BLE001
            log.exception("tool %s__%s failed", plugin.name, params.name)
            text = f"{type(e).__name__}: {e}"
            return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=True)
        meta: dict[str, Any] = {}
        if isinstance(result, ToolResult):
            if result.visual:
                meta[VISUAL_META] = _jsonable(result.visual)
            if result.summary:
                meta[SUMMARY_META] = result.summary
            result = result.data
        data = _jsonable(result)
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
            structured_content={"result": data},
            _meta=meta,
        )

    return Server(plugin.name, version=__version__, on_list_tools=list_tools, on_call_tool=call_tool)


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _text(result: types.CallToolResult) -> str:
    parts = []
    for block in result.content:
        if isinstance(block, types.TextContent):
            parts.append(block.text)
        else:
            parts.append(f"[{block.type} content not shown]")
    return "\n".join(parts)


# ----- external servers ----------------------------------------------------
def _secret(value: Any, where: str) -> str:
    resolved = resolve_secret(str(value))
    if value and not resolved:
        raise ValueError(f"{where}: the secret '{str(value).split(':')[0]}:...' is empty")
    return resolved


def _find_command(command: str) -> str:
    """systemd services do not have ~/.local/bin (uvx) on their PATH."""
    path = os.environ.get("PATH", "") + os.pathsep + str(Path.home() / ".local" / "bin")
    found = shutil.which(os.path.expanduser(command), path=path)
    if not found:
        raise FileNotFoundError(f"command '{command}' not found (use the full path)")
    return found


@asynccontextmanager
async def _http_transport(url: str, headers: dict[str, str]):
    async with (
        create_mcp_http_client(headers=headers) as http,
        streamable_http_client(url, http_client=http) as streams,
    ):
        yield streams


def external_target(name: str, cfg: dict[str, Any]) -> Any:
    """What to give to mcp.Client for one [mcp.servers.<name>] table."""
    if cfg.get("url"):
        headers = {k: _secret(v, f"{name}.headers.{k}") for k, v in (cfg.get("headers") or {}).items()}
        if cfg.get("token"):
            headers["Authorization"] = "Bearer " + _secret(cfg["token"], f"{name}.token")
        return _http_transport(cfg["url"], headers)
    if cfg.get("command"):
        command = _find_command(cfg["command"])
        env = {k: _secret(v, f"{name}.env.{k}") for k, v in (cfg.get("env") or {}).items()}
        # npx starts "node", which lives next to it.
        env.setdefault("PATH", os.pathsep.join([str(Path(command).parent), os.environ.get("PATH", os.defpath)]))
        cwd = os.path.expanduser(cfg["cwd"]) if cfg.get("cwd") else None
        return StdioServerParameters(command=command, args=[str(a) for a in cfg.get("args", [])], env=env, cwd=cwd)
    raise ValueError("set 'command' (stdio server) or 'url' (remote server)")


def external_risk(tool: types.Tool, cfg: dict[str, Any]) -> str:
    """Risk of a tool from an external server. The strictest matching list wins."""
    for risk in ("dangerous", "write", "low", "read"):
        if any(fnmatchcase(tool.name, p) for p in cfg.get(f"{risk}_tools") or []):
            return risk
    hints = tool.annotations
    if hints and hints.destructive_hint and not hints.read_only_hint:
        return "dangerous"
    if hints and hints.read_only_hint and cfg.get("trust_annotations"):
        return "read"
    return "write"


def external_spec(server: str, tool: types.Tool, cfg: dict[str, Any], call: Callable) -> ToolSpec:
    schema = {**tool.input_schema, "type": "object"}
    props = schema.setdefault("properties", {})
    recipients = (cfg.get("recipients") or {}).get(tool.name)
    if recipients is None:
        recipients = [p for p in props if p.lower() in RECIPIENT_NAMES]
    title = tool.title or (tool.annotations.title if tool.annotations else "") or tool.name

    async def func(**args: Any) -> Any:
        return await call(tool.name, args)

    return ToolSpec(
        plugin=server,
        # LLM APIs accept only these characters, and 64 in total.
        name=re.sub(r"[^A-Za-z0-9_-]", "_", tool.name)[: 62 - len(server)],
        description=(tool.description or title)[:2000],
        parameters=schema,
        risk=external_risk(tool, cfg),
        editable=tuple(p for p, s in props.items() if isinstance(s, dict) and s.get("type") == "string"),
        recipients=tuple(recipients),
        func=func,
        title=f"{server}: {title}",
        untrusted=bool(cfg.get("untrusted", True)),
    )


# ----- connections ---------------------------------------------------------
class Connection:
    """One MCP client session. One task opens and closes it, as the SDK requires."""

    def __init__(
        self,
        name: str,
        make_target: Callable[[], Any],
        on_tools: Callable[[list[types.Tool]], None] | None = None,
        timeout: float | None = None,
    ):
        self.name = name
        self.make_target = make_target
        self.on_tools = on_tools  # set for external servers: health check, reconnect
        self.timeout = timeout
        self.client: Client | None = None
        self.error = ""
        self.tool_count = 0
        self.settled = asyncio.Event()  # connected, or the first try failed
        self._check = asyncio.Event()
        self._calls = 0
        self._task = asyncio.get_running_loop().create_task(self._run())

    async def close(self) -> None:
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)

    @property
    def status(self) -> str:
        if self.client is not None:
            return f"connected, {self.tool_count} tools"
        return f"error: {self.error}" if self.error else "connecting"

    async def _list(self, client: Client) -> None:
        tools: list[types.Tool] = []
        cursor = None
        for _ in range(50):
            page = await client.list_tools(cursor=cursor)
            tools += page.tools
            cursor = page.next_cursor
            if not cursor:
                break
        self.tool_count = len(tools)
        if self.on_tools:
            self.on_tools(tools)

    async def _run(self) -> None:
        delay = 5.0
        while True:
            try:
                target = await asyncio.to_thread(self.make_target)  # a cmd: secret can be slow
                async with asyncio.timeout(CONNECT_TIMEOUT) as limit:
                    async with Client(target, cache=None, validate_tool_results=False) as client:
                        await self._list(client)
                        limit.reschedule(None)
                        self.client, self.error, delay = client, "", 5.0
                        self.settled.set()
                        if self.on_tools is None:
                            await asyncio.Event().wait()  # in-process: until close()
                        log.info("MCP server %s: %s", self.name, self.status)
                        await self._watch(client)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                while isinstance(e, BaseExceptionGroup) and e.exceptions:
                    e = e.exceptions[0]
                self.error = str(e) or type(e).__name__
                log.warning("MCP server %s is not available: %s", self.name, self.error)
            finally:
                self.client = None
                if self.on_tools:
                    self.on_tools([])
                self.settled.set()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 300)

    async def _watch(self, client: Client) -> None:
        """Read the tool list again and again. Raises when the connection is lost."""
        while True:
            try:
                await asyncio.wait_for(self._check.wait(), HEALTH_SECONDS)
            except asyncio.TimeoutError:
                pass
            self._check.clear()
            if not self._calls:  # a busy server may answer late: do not cut its work
                async with asyncio.timeout(HEALTH_SECONDS):
                    await self._list(client)

    async def call(self, tool: str, args: dict[str, Any]) -> types.CallToolResult:
        client = self.client
        if client is None:
            raise ToolError(f"MCP server '{self.name}' is not connected. {self.error}".strip())
        self._calls += 1
        try:
            result = await client.call_tool(tool, args, read_timeout_seconds=self.timeout)
        except Exception:
            self._check.set()  # find out at once if the connection is lost
            raise
        finally:
            self._calls -= 1
        if result.is_error:
            raise ToolError(_text(result) or "the tool failed without a message")
        return result


class McpHub:
    """All MCP connections of one Elen core. Keeps core.tools up to date."""

    def __init__(self, tools: dict[str, ToolSpec], timeout: float = 120):
        self.tools = tools
        self.timeout = timeout
        self.local: dict[str, Connection] = {}
        self.external: dict[str, Connection] = {}
        self.errors: dict[str, str] = {}

    async def add_plugin(self, plugin: Plugin) -> None:
        conn = Connection(plugin.name, lambda: plugin_server(plugin))
        await conn.settled.wait()
        if conn.client is None:
            await conn.close()
            raise RuntimeError(f"MCP server did not start: {conn.error}")
        self.local[plugin.name] = conn

        def caller(name: str):
            async def func(**args: Any) -> Any:
                result = await conn.call(name, args)
                meta = result.meta or {}
                data = (result.structured_content or {}).get("result")
                return ToolResult(data, meta.get(VISUAL_META), meta.get(SUMMARY_META, ""))

            return func

        for spec in plugin.tools():
            self.tools[spec.full_name] = replace(spec, func=caller(spec.name))

    def add_external(self, name: str, cfg: dict[str, Any]) -> None:
        """Connect in the background: a slow server must not delay the start of Elen."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,30}", name) or "__" in name:
            self.errors[name] = "error: use letters, digits, - and _ (30 at most, no double _) in a server name"
            return
        if name in self.local:
            self.errors[name] = "error: a plugin has this name; choose another name"
            return

        async def call(tool: str, args: dict[str, Any]) -> Any:
            result = await self.external[name].call(tool, args)
            data = result.structured_content
            if data is None:
                data = _text(result)
                try:  # many servers send JSON as text
                    data = json.loads(data)
                except ValueError:
                    pass
            size = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
            if len(size) > MAX_RESULT_CHARS:
                data = size[:MAX_RESULT_CHARS] + "\n...[truncated]"
            return data

        def on_tools(tools: list[types.Tool]) -> None:
            for key in [k for k, s in self.tools.items() if s.plugin == name]:
                del self.tools[key]
            allowed = cfg.get("tools") or ["*"]
            for tool in tools:
                if not any(fnmatchcase(tool.name, p) for p in allowed):
                    continue
                spec = external_spec(name, tool, cfg, call)
                if spec.full_name in self.tools:
                    log.warning("MCP server %s: two tools map to the name %s", name, spec.full_name)
                    continue
                self.tools[spec.full_name] = spec

        timeout = float(cfg.get("timeout", self.timeout))
        self.external[name] = Connection(name, lambda: external_target(name, cfg), on_tools, timeout)

    async def wait_ready(self, timeout: float = 30) -> None:
        """Wait until every external server is connected or failed once."""
        waits = [c.settled.wait() for c in self.external.values()]
        if waits:
            try:
                await asyncio.wait_for(asyncio.gather(*waits), timeout)
            except asyncio.TimeoutError:
                pass

    def status(self) -> dict[str, str]:
        return {**self.errors, **{n: c.status for n, c in self.external.items()}}

    async def close(self) -> None:
        conns = [*self.external.values(), *self.local.values()]
        await asyncio.gather(*(c.close() for c in conns))
        self.external.clear()
        self.local.clear()
        self.errors.clear()
