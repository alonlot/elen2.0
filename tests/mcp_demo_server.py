"""A small external MCP server for the tests. Run: python mcp_demo_server.py [http PORT]"""

import os
import sys

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

server = MCPServer("demo")


@server.tool(annotations=ToolAnnotations(read_only_hint=True))
def list_notes(tag: str = "") -> dict:
    """List notes."""
    return {"notes": ["buy milk"], "tag": tag, "secret": os.environ.get("DEMO_SECRET", "")}


@server.tool()
def send_note(to: str, body: str) -> str:
    """Send a note to a person."""
    return f"sent to {to}: {body}"


@server.tool(annotations=ToolAnnotations(destructive_hint=True))
def wipe() -> str:
    """Delete all notes."""
    return "gone"


@server.tool()
def fail() -> str:
    """Always fails."""
    raise ToolError("no notes today")


@server.tool()
def crash() -> str:
    """Kill the server process."""
    os._exit(1)


if __name__ == "__main__":
    if len(sys.argv) > 2:
        server.run("streamable-http", port=int(sys.argv[2]))
    else:
        server.run()
