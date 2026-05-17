# ADR-001: MCP as the Agent-Tool Interface

## Status
Accepted

## Context

We need a protocol for AI agents (running in Cursor or as standalone Python
processes) to interact with dbt and Snowflake. Options considered:

1. **Direct API calls** — agents call Snowflake connectors and shell out to dbt directly
2. **REST API wrapper** — build an HTTP service around dbt/Snowflake
3. **MCP (Model Context Protocol)** — expose tools via the open MCP standard

## Decision

We chose **MCP** as the interface layer between agents and infrastructure tools.

## Rationale

- **Cursor-native**: Cursor IDE supports MCP servers natively, so the same tools
  that agents call programmatically also work in conversational Cursor chat.
- **Standardized**: MCP is an open protocol with SDKs in JS and Python. Any
  MCP-compatible client (Claude Desktop, Cursor, custom agents) can use our tools.
- **Security boundary**: The MCP server enforces read-only SQL policies, preventing
  agents from executing destructive operations.
- **Composability**: New tools (e.g., Great Expectations, Elementary) can be added
  to the server without changing agent code.
- **Prompt templates**: MCP supports server-side prompt templates, enabling
  reusable, version-controlled agent instructions.

## Consequences

- We maintain a Node.js MCP server alongside the Python agents.
- Agents that need higher-throughput Snowflake access (anomaly detection on large
  datasets) can bypass MCP and use `snowflake-connector-python` directly.
- The MCP server must be started before Cursor or agents can function.

## Alternatives Rejected

- **Direct API**: Tight coupling; no reuse in Cursor; no built-in safety layer.
- **REST wrapper**: More infrastructure to maintain; not natively supported by Cursor
  (would need a custom MCP adapter anyway).
