"""Exercise the connector using the official SDK client."""
import asyncio
import json
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    server = Path(__file__).with_name("mcp_server.py")
    async with stdio_client(StdioServerParameters(command=sys.executable, args=[str(server)])) as (reader, writer):
        async with ClientSession(reader, writer) as client:
            handshake = await client.initialize()
            catalog = await client.list_tools()
            print("MCP protocol", handshake.protocolVersion)
            print("Discovered tools")
            for tool in catalog.tools:
                print(f"  {tool.name}  readOnly={tool.annotations.readOnlyHint}")
            print("Search query: Alder")
            result = await client.call_tool("search_accounts", {"query":"Alder","limit":3})
            if result.isError:
                raise RuntimeError("Account search failed.")
            print(json.dumps(result.structuredContent, indent=2))
            print("Match results for account 1")
            result = await client.call_tool("find_similar_accounts", {"account_id":1,"limit":3})
            if result.isError:
                raise RuntimeError("Account matching failed.")
            for row in result.structuredContent["result"]:
                print(f'  {row["score"]:>5.1f}  {row["name"]}  |  {", ".join(row["shared_terms"])}')

if __name__ == "__main__":
    asyncio.run(main())
