"""Local, read-only MCP connector. Uses the official Python SDK over stdio."""
import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field
from typing import Annotated

from crm import database, find_similar, list_accounts

server = FastMCP("CRM-Foundry")
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

def crm_database():
    path = Path(os.environ.get("FOUNDRY_DB", "instance/crm.sqlite3"))
    return database(path, read_only=True) if path.is_file() else database()

@server.tool(annotations=READ_ONLY)
def search_accounts(query: Annotated[str, Field(max_length=80)] = "", limit: Annotated[int, Field(ge=1, le=20)] = 10) -> list[dict]:
    """Find CRM accounts by literal name, industry or country."""
    with crm_database() as connection:
        return list_accounts(connection, query.strip(), limit)

@server.tool(annotations=READ_ONLY)
def find_similar_accounts(account_id: Annotated[int, Field(ge=1)], limit: Annotated[int, Field(ge=1, le=20)] = 5) -> list[dict]:
    """Rank similar accounts and return the score breakdown and matched terms."""
    with crm_database() as connection:
        return find_similar(connection, account_id, limit)

if __name__ == "__main__":
    server.run(transport="stdio")
