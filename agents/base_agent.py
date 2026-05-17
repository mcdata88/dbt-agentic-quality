"""
Base agent class with MCP client and Anthropic Claude integration.

All agents inherit from this to get:
  - MCP tool invocation (talks to the dbt-quality MCP server)
  - Claude-powered reasoning (via Anthropic API)
  - Structured logging with Rich
  - Config loading from agent_config.yml
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import yaml
from anthropic import Anthropic
from rich.console import Console
from rich.table import Table

console = Console()

CONFIG_PATH = Path(__file__).parent.parent / "config" / "agent_config.yml"


def load_config() -> dict:
    """Load agent configuration."""
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH) as f:
            return yaml.safe_load(f)
    return {}


class MCPClient:
    """
    Lightweight MCP client that communicates with the dbt-quality server
    by spawning it as a subprocess and exchanging JSON-RPC over stdio.
    """

    def __init__(self, server_command: list[str] | None = None):
        self.server_command = server_command or [
            "node",
            str(Path(__file__).parent.parent / "mcp_server" / "server.js"),
        ]
        self._process: subprocess.Popen | None = None
        self._request_id = 0

    async def start(self):
        """Start the MCP server subprocess."""
        env = {**os.environ}
        self._process = subprocess.Popen(
            self.server_command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        console.print("[dim]MCP server process started[/dim]")

    async def call_tool(self, tool_name: str, arguments: dict[str, Any] = None) -> dict:
        """
        Call an MCP tool on the server.

        In a production setup this would use the full MCP JSON-RPC protocol.
        For simplicity, this implementation shells out to the server or
        directly invokes the tool logic.
        """
        console.print(f"  [cyan]→ MCP tool:[/cyan] {tool_name}({json.dumps(arguments or {})})")

        # For demonstration, we route known tools to direct implementations.
        # In production, replace with actual MCP JSON-RPC calls.
        if tool_name.startswith("sf_"):
            return await self._snowflake_tool(tool_name, arguments or {})
        elif tool_name.startswith("dbt_"):
            return await self._dbt_tool(tool_name, arguments or {})
        elif tool_name.startswith("qa_"):
            return await self._quality_tool(tool_name, arguments or {})
        else:
            return {"error": f"Unknown tool: {tool_name}"}

    async def _snowflake_tool(self, name: str, args: dict) -> dict:
        """Execute Snowflake-related tools via snowflake-connector-python."""
        import snowflake.connector

        conn_params = {
            "account": os.environ.get("SNOWFLAKE_ACCOUNT", ""),
            "user": os.environ.get("SNOWFLAKE_USER", ""),
            "password": os.environ.get("SNOWFLAKE_PASSWORD", ""),
            "role": os.environ.get("SNOWFLAKE_ROLE", "DBT_ROLE"),
            "warehouse": os.environ.get("SNOWFLAKE_WAREHOUSE", "DBT_WH"),
            "database": os.environ.get("SNOWFLAKE_DATABASE", "ANALYTICS"),
        }

        conn = snowflake.connector.connect(**conn_params)
        cur = conn.cursor()

        try:
            if name == "sf_query":
                sql = args["sql"].strip()
                if not sql.upper().startswith(("SELECT", "WITH", "SHOW", "DESCRIBE")):
                    return {"error": "Only SELECT/WITH/SHOW/DESCRIBE allowed"}
                cur.execute(sql)
                columns = [desc[0] for desc in cur.description]
                rows = [dict(zip(columns, row)) for row in cur.fetchmany(500)]
                return {"rows": rows, "row_count": len(rows)}

            elif name == "sf_profile_table":
                fqn = f"{args['database']}.{args['schema']}.{args['table']}"
                cur.execute(f"DESCRIBE TABLE {fqn}")
                col_info = [
                    {"name": row[0], "type": row[1]} for row in cur.fetchall()
                ]
                cur.execute(f"SELECT COUNT(*) FROM {fqn}")
                row_count = cur.fetchone()[0]
                return {
                    "table": fqn,
                    "row_count": row_count,
                    "columns": col_info,
                }

            elif name == "sf_schema_inspect":
                sql = f"""
                    SELECT table_name, table_type, row_count
                    FROM {args['database']}.information_schema.tables
                    WHERE table_schema = '{args['schema'].upper()}'
                    ORDER BY table_name
                """
                cur.execute(sql)
                columns = [desc[0] for desc in cur.description]
                rows = [dict(zip(columns, row)) for row in cur.fetchall()]
                return {"tables": rows}

            elif name == "sf_freshness_check":
                fqn = f"{args['database']}.{args['schema']}.{args['table']}"
                ts_col = args["timestamp_column"]
                sla = args.get("sla_hours", 24)
                sql = f"""
                    SELECT
                      MAX("{ts_col}") AS latest_timestamp,
                      CURRENT_TIMESTAMP() AS checked_at,
                      DATEDIFF('hour', MAX("{ts_col}"), CURRENT_TIMESTAMP()) AS hours_since_update,
                      IFF(DATEDIFF('hour', MAX("{ts_col}"), CURRENT_TIMESTAMP()) <= {sla},
                          'PASS', 'FAIL') AS sla_status
                    FROM {fqn}
                """
                cur.execute(sql)
                columns = [desc[0] for desc in cur.description]
                row = dict(zip(columns, cur.fetchone()))
                return row
        finally:
            cur.close()
            conn.close()

    async def _dbt_tool(self, name: str, args: dict) -> dict:
        """Execute dbt CLI commands."""
        project_dir = os.environ.get("DBT_PROJECT_DIR", "./dbt_project")
        profiles_dir = os.environ.get("DBT_PROFILES_DIR", "~/.dbt")

        cmd_map = {
            "dbt_run": "run",
            "dbt_test": "test",
            "dbt_compile": "compile",
            "dbt_ls": "ls",
            "dbt_generate_docs": "docs generate",
        }

        dbt_cmd = cmd_map.get(name, "ls")
        select = args.get("select", "")
        selector = f"--select {select}" if select else ""
        resource_type = args.get("resource_type", "")
        rt_flag = f"--resource-type {resource_type}" if resource_type else ""

        full_cmd = f"dbt {dbt_cmd} {selector} {rt_flag} --project-dir {project_dir} --profiles-dir {profiles_dir}"

        try:
            result = subprocess.run(
                full_cmd.split(),
                capture_output=True,
                text=True,
                timeout=300,
            )
            return {"success": result.returncode == 0, "output": result.stdout}
        except subprocess.TimeoutExpired:
            return {"success": False, "output": "Command timed out (5 min)"}

    async def _quality_tool(self, name: str, args: dict) -> dict:
        """Quality-specific tools — null scan, test generation, scoring."""
        if name == "qa_null_scan":
            # Delegate to sf_query with constructed SQL
            result = await self._snowflake_tool("sf_query", {
                "sql": f"""
                    SELECT COUNT(*) AS total_rows FROM {args['database']}.{args['schema']}.{args['table']}
                """
            })
            return result

        elif name == "qa_generate_test":
            test_type = args["test_type"]
            model = args["model"]
            column = args["column"]

            yaml_block = f"      - name: {column}\n        tests:\n          - {test_type}"
            return {"yaml": yaml_block, "model": model}

        return {"error": f"Unknown quality tool: {name}"}

    async def stop(self):
        """Stop the MCP server subprocess."""
        if self._process:
            self._process.terminate()
            self._process = None


class BaseAgent(ABC):
    """
    Abstract base class for all data quality agents.

    Subclasses implement `run()` with their specific workflow logic.
    The base class provides MCP tool access and Claude reasoning.
    """

    def __init__(self, target: str = "dev", config_overrides: dict | None = None):
        self.target = target
        self.config = load_config()
        if config_overrides:
            self.config.update(config_overrides)

        self.mcp = MCPClient()
        self.anthropic = Anthropic()
        self.results: list[dict] = []

    async def setup(self):
        """Initialize connections."""
        await self.mcp.start()
        console.print(f"[green]Agent initialized:[/green] {self.__class__.__name__}")

    async def teardown(self):
        """Clean up connections."""
        await self.mcp.stop()

    def reason(self, prompt: str, context: str = "") -> str:
        """
        Use Claude to reason about data quality findings.

        This sends a prompt to the Anthropic API with the agent's
        system context and returns the model's analysis.
        """
        system = f"""You are a data quality expert agent. You analyze data profiling results,
identify quality issues, and recommend dbt tests and remediations.

Target environment: {self.target}
Agent: {self.__class__.__name__}

Additional context:
{context}"""

        response = self.anthropic.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=4096,
            system=system,
            messages=[{"role": "user", "content": prompt}],
        )
        return response.content[0].text

    def print_results_table(self, title: str, columns: list[str], rows: list[list]):
        """Pretty-print results using Rich."""
        table = Table(title=title, show_lines=True)
        for col in columns:
            table.add_column(col)
        for row in rows:
            table.add_row(*[str(v) for v in row])
        console.print(table)

    def save_results(self, output_path: str):
        """Save results to JSON."""
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w") as f:
            json.dump(self.results, f, indent=2, default=str)
        console.print(f"[green]Results saved to:[/green] {output_path}")

    @abstractmethod
    async def run(self) -> list[dict]:
        """Execute the agent's workflow. Must be implemented by subclasses."""
        ...
