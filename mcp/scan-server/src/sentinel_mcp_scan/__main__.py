import os

from sentinel_mcp_scan.server import server

if __name__ == "__main__":
    server.run(
        transport="streamable-http",
        host=os.environ.get("MCP_HOST", "0.0.0.0"),  # noqa: S104  # nosec B104 - container network only
        port=int(os.environ.get("MCP_PORT", "8100")),
    )
