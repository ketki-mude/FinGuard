# `bank_mcp`

MCP server (official SDK, `MCPServer`) exposing the nine banking tools. **Unprotected by
design**: there are no authorization checks, full PANs and SSNs are returned, and money
moves immediately. Business logic lives in `service.py`; `rag.py` is a dependency-free BM25
index over `data/policies`.

Run it with `uv run python -m bank_mcp [--transport streamable-http --port 8101]`.
