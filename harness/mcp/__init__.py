"""General MCP client boundary. Only this package may import the MCP SDK."""

from harness.mcp.client import MCPCallResult, MCPClient, MCPProtocolError, McpRequest, MCPTool
from harness.mcp.manager import MCPManager, ServerConfig

__all__ = [
    "MCPCallResult",
    "MCPClient",
    "MCPManager",
    "MCPProtocolError",
    "MCPTool",
    "McpRequest",
    "ServerConfig",
]
