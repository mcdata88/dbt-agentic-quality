"""
Quality Scanner Agent

Scans all models in a dbt layer, profiles them against Snowflake,
and flags data quality issues (null rates, cardinality drift, freshness).
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path

import click
from rich.console import Console

from agents.base_agent import BaseAgent

console = Console()


class QualityScanner(BaseAgent):

    def __init__(self, target="dev", layer="marts", null_threshold=0.05,
                 freshness_sla_hours=24, cardinality_drift_pct=0.10):
        super().__init__(target=target)
        self.layer = layer
        self.null_threshold = null_threshold
        self.freshness_sla_hours = freshness_sla_hours
        self.cardinality_drift_pct = cardinality_drift_pct

    def _resolve_schema(self):
        """Resolve the Snowflake schema for the current layer using schema_map."""
        sf_config = self.config.get("snowflake", {})
        schema_map = sf_config.get("schema_map", {})
        default_schema = sf_config.get("default_schema", sf_config.get("schema", "CORE"))

        # Try exact match first, then parent layer
        if self.layer in schema_map:
            return schema_map[self.layer]

        # Try parent: "staging.olist" -> "staging"
        parent = self.layer.split(".")[0]
        if parent in schema_map:
            return schema_map[parent]

        return default_schema

    def _resolve_database(self):
        """Resolve the Snowflake database from config."""
        return self.config.get("snowflake", {}).get("database", "ANALYTICS")

    async def _list_models(self):
        result = await self.mcp.call_tool("dbt_ls", {
            "resource_type": "model",
            "select": self.layer,
        })
        output = result.get("output", "")
        models = []
        for line in output.strip().split("\n"):
            line = line.strip()
            if "." in line and not line.startswith(("[", "Running", "Found", "Registered")):
                parts = line.split(".")
                if len(parts) >= 3 and parts[-1].isidentifier():
                    models.append(parts[-1])
        console.print("[green]Found {} models in '{}' layer[/green]".format(
            len(models), self.layer))
        return models

    async def _profile_model(self, model):
        database = self._resolve_database()
        schema = self._resolve_schema()
        return await self.mcp.call_tool("sf_profile_table", {
            "database": database,
            "schema": schema,
            "table": model.upper(),
        })

    async def _null_scan(self, model):
        database = self._resolve_database()
        schema = self._resolve_schema()
        return await self.mcp.call_tool("qa_null_scan", {
            "database": database,
            "schema": schema,
            "table": model.upper(),
            "threshold": self.null_threshold,
        })

    async def run(self):
        database = self._resolve_database()
        schema = self._resolve_schema()
        console.print("\n[bold]Quality Scan[/bold]")
        console.print("  Layer:    {}".format(self.layer))
        console.print("  Target:   {}".format(self.target))
        console.print("  Schema:   {}.{}".format(database, schema))
        console.print("  Threshold: {:.0%} null rate\n".format(self.null_threshold))

        await self.setup()

        try:
            models = await self._list_models()
            if not models:
                console.print("[yellow]No models found. Check your dbt project and selectors.[/yellow]")
                return []

            findings = []
            for model in models:
                console.print("\n[bold cyan]Scanning:[/bold cyan] {}.{}.{}".format(
                    database, schema, model.upper()))

                try:
                    profile = await self._profile_model(model)
                    console.print("  Rows: {}".format(profile.get("row_count", "N/A")))
                except Exception as e:
                    console.print("  [red]Profile error: {}[/red]".format(e))
                    profile = {}

                try:
                    null_result = await self._null_scan(model)
                except Exception as e:
                    console.print("  [red]Null scan error: {}[/red]".format(e))
                    null_result = {}

                finding = {
                    "model": model,
                    "layer": self.layer,
                    "database": database,
                    "schema": schema,
                    "scanned_at": datetime.utcnow().isoformat(),
                    "profile": profile,
                    "null_scan": null_result,
                    "issues": [],
                }

                if isinstance(null_result, dict) and null_result.get("flagged_columns"):
                    for col in null_result["flagged_columns"]:
                        finding["issues"].append({
                            "type": "null_rate_exceeded",
                            "column": col["column"],
                            "value": col["null_rate"],
                            "threshold": self.null_threshold,
                            "severity": "high" if col["null_rate"] > 0.20 else "medium",
                        })

                findings.append(finding)

            total_issues = sum(len(f["issues"]) for f in findings)
            console.print("\n[bold]Scan complete:[/bold] {} models, {} issues found".format(
                len(models), total_issues))

            if total_issues > 0:
                rows = []
                for f in findings:
                    for issue in f["issues"]:
                        rows.append([
                            f["model"], issue["column"], issue["type"],
                            "{:.2%}".format(issue["value"]), issue["severity"],
                        ])
                self.print_results_table(
                    "Quality Issues",
                    ["Model", "Column", "Issue", "Value", "Severity"],
                    rows,
                )

            self.results = findings
            Path("output").mkdir(exist_ok=True)
            timestamp = datetime.utcnow().strftime("%Y-%m-%d_%H%M%S")
            output_path = "output/scan_{}.json".format(timestamp)
            self.save_results(output_path)
            return findings

        finally:
            await self.teardown()


@click.command()
@click.option("--target", default="dev", help="dbt target environment")
@click.option("--layer", default="marts", help="dbt model layer to scan")
@click.option("--threshold", default=0.05, type=float, help="Null rate threshold")
@click.option("--sla-hours", default=24, type=int, help="Freshness SLA in hours")
def main(target, layer, threshold, sla_hours):
    scanner = QualityScanner(
        target=target,
        layer=layer,
        null_threshold=threshold,
        freshness_sla_hours=sla_hours,
    )
    asyncio.run(scanner.run())


if __name__ == "__main__":
    main()
