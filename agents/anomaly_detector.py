"""
Anomaly Detector Agent

Runs statistical anomaly detection on dbt models using z-score
and IQR methods. Auto-detects date columns and adapts the lookback
window to the actual data range.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path

import click
import numpy as np
from rich.console import Console
from rich.table import Table

from agents.base_agent import BaseAgent

console = Console()

# Candidate date column names in priority order
DATE_COLUMN_CANDIDATES = [
    "ordered_at",
    "created_at",
    "updated_at",
    "delivered_at",
    "loaded_at",
    "event_timestamp",
    "order_purchase_timestamp",
    "check_date",
]


class AnomalyDetector(BaseAgent):
    """
    Detects statistical anomalies in dbt model data.

    Workflow:
    1. Discover models in a layer (or use explicit list)
    2. Find numeric and date columns per model
    3. Query daily aggregates over the data's actual date range
    4. Apply z-score and IQR detection
    5. Deduplicate and summarize findings
    """

    SENSITIVITY_MAP = {
        "low": 3.0,
        "medium": 2.0,
        "high": 1.5,
    }

    def __init__(
        self,
        target="dev",
        layer=None,
        lookback_days=30,
        sensitivity="medium",
        models=None,
    ):
        super().__init__(target=target)
        self.layer = layer
        self.lookback_days = lookback_days
        self.sensitivity = sensitivity
        self.z_threshold = self.SENSITIVITY_MAP.get(sensitivity, 2.0)
        self.models = models or []

    def _resolve_schema(self, layer=None):
        """Resolve Snowflake schema from config schema_map."""
        layer = layer or self.layer or "marts"
        sf_config = self.config.get("snowflake", {})
        schema_map = sf_config.get("schema_map", {})
        default_schema = sf_config.get("default_schema", sf_config.get("schema", "CORE"))

        if layer in schema_map:
            return schema_map[layer]
        parent = layer.split(".")[0]
        if parent in schema_map:
            return schema_map[parent]
        return default_schema

    def _resolve_database(self):
        return self.config.get("snowflake", {}).get("database", "ANALYTICS")

    async def _discover_models(self):
        """Discover models from a dbt layer if no explicit list given."""
        if self.models:
            return self.models

        if not self.layer:
            console.print("[yellow]No models or layer specified.[/yellow]")
            return []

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
        return models

    async def _get_table_columns(self, model):
        """Get all columns with their types from a Snowflake table."""
        database = self._resolve_database()
        schema = self._resolve_schema()

        result = await self.mcp.call_tool("sf_query", {
            "sql": """
                SELECT column_name, data_type
                FROM {db}.information_schema.columns
                WHERE table_schema = '{sch}'
                  AND table_name = '{tbl}'
                ORDER BY ordinal_position
            """.format(db=database, sch=schema.upper(), tbl=model.upper())
        })

        return result.get("rows", [])

    def _find_numeric_columns(self, columns):
        """Filter to numeric columns only."""
        numeric_types = ("NUMBER", "FLOAT", "DECIMAL", "INT", "BIGINT", "DOUBLE", "NUMERIC")
        result = []
        for col in columns:
            name = col.get("COLUMN_NAME", col.get("column_name", ""))
            dtype = col.get("DATA_TYPE", col.get("data_type", "")).upper()
            if any(t in dtype for t in numeric_types):
                result.append(name)
        return result

    def _find_date_column(self, columns):
        """Find the best date/timestamp column from candidates.
        Returns the column name in UPPERCASE for Snowflake quoted identifiers."""
        col_names_upper = [
            col.get("COLUMN_NAME", col.get("column_name", "")).upper()
            for col in columns
        ]

        # Check candidates in priority order
        for candidate in DATE_COLUMN_CANDIDATES:
            if candidate.upper() in col_names_upper:
                return candidate.upper()

        # Fallback: any column with a date/timestamp data type
        date_types = ("DATE", "TIMESTAMP", "TIMESTAMP_NTZ", "TIMESTAMP_LTZ", "TIMESTAMP_TZ")
        for col in columns:
            name = col.get("COLUMN_NAME", col.get("column_name", ""))
            dtype = col.get("DATA_TYPE", col.get("data_type", "")).upper()
            if any(t in dtype for t in date_types):
                return name.upper()

        return None

    async def _get_date_range(self, model, date_column):
        """Get the actual date range in the table to adapt the lookback window."""
        database = self._resolve_database()
        schema = self._resolve_schema()
        fqn = "{}.{}.{}".format(database, schema, model.upper())

        result = await self.mcp.call_tool("sf_query", {
            "sql": """
                SELECT
                    MIN("{dc}")::date AS min_date,
                    MAX("{dc}")::date AS max_date,
                    DATEDIFF('day', MIN("{dc}"), MAX("{dc}")) AS date_span_days
                FROM {fqn}
                WHERE "{dc}" IS NOT NULL
            """.format(dc=date_column, fqn=fqn)
        })

        rows = result.get("rows", [])
        if not rows:
            return None, None, 0

        row = rows[0]
        min_date = row.get("MIN_DATE", row.get("min_date"))
        max_date = row.get("MAX_DATE", row.get("max_date"))
        span = row.get("DATE_SPAN_DAYS", row.get("date_span_days", 0))
        return min_date, max_date, span

    async def _get_daily_aggregates(self, model, column, date_column, max_date):
        """Query daily aggregates for a numeric column over the lookback window."""
        database = self._resolve_database()
        schema = self._resolve_schema()
        fqn = "{}.{}.{}".format(database, schema, model.upper())

        # Use actual max_date minus lookback, not CURRENT_DATE
        result = await self.mcp.call_tool("sf_query", {
            "sql": """
                SELECT
                    DATE_TRUNC('day', "{dc}")::date AS metric_date,
                    COUNT(*) AS row_count,
                    AVG("{col}")::float AS avg_value,
                    MEDIAN("{col}")::float AS median_value,
                    STDDEV("{col}")::float AS stddev_value,
                    MIN("{col}")::float AS min_value,
                    MAX("{col}")::float AS max_value,
                    SUM(IFF("{col}" IS NULL, 1, 0)) AS null_count
                FROM {fqn}
                WHERE "{dc}" >= DATEADD('day', -{lb}, '{md}'::date)
                  AND "{dc}" IS NOT NULL
                GROUP BY 1
                ORDER BY 1
            """.format(
                dc=date_column,
                col=column,
                fqn=fqn,
                lb=self.lookback_days,
                md=max_date,
            )
        })

        return result.get("rows", [])

    def _detect_zscore_anomalies(self, daily_data, column):
        """Detect anomalies using z-score method."""
        values = []
        for d in daily_data:
            v = d.get("AVG_VALUE", d.get("avg_value"))
            if v is not None:
                values.append(float(v))

        if len(values) < 5:
            return []

        arr = np.array(values)
        mean = float(np.mean(arr))
        std = float(np.std(arr))

        if std == 0:
            return []

        anomalies = []
        valid_idx = 0
        for d in daily_data:
            v = d.get("AVG_VALUE", d.get("avg_value"))
            if v is None:
                continue
            val = float(v)
            z = abs(val - mean) / std
            if z > self.z_threshold:
                anomalies.append({
                    "date": str(d.get("METRIC_DATE", d.get("metric_date", ""))),
                    "column": column,
                    "method": "z_score",
                    "value": round(val, 4),
                    "z_score": round(z, 3),
                    "mean": round(mean, 4),
                    "std": round(std, 4),
                    "severity": "high" if z > 3.0 else "medium",
                    "direction": "above" if val > mean else "below",
                })
            valid_idx += 1

        return anomalies

    def _detect_iqr_anomalies(self, daily_data, column):
        """Detect anomalies using IQR method."""
        values = []
        for d in daily_data:
            v = d.get("AVG_VALUE", d.get("avg_value"))
            if v is not None:
                values.append(float(v))

        if len(values) < 5:
            return []

        arr = np.array(values)
        q1 = float(np.percentile(arr, 25))
        q3 = float(np.percentile(arr, 75))
        iqr = q3 - q1

        if iqr == 0:
            return []

        lower_bound = q1 - 1.5 * iqr
        upper_bound = q3 + 1.5 * iqr

        anomalies = []
        for d in daily_data:
            v = d.get("AVG_VALUE", d.get("avg_value"))
            if v is None:
                continue
            val = float(v)
            if val < lower_bound or val > upper_bound:
                anomalies.append({
                    "date": str(d.get("METRIC_DATE", d.get("metric_date", ""))),
                    "column": column,
                    "method": "iqr",
                    "value": round(val, 4),
                    "lower_bound": round(lower_bound, 4),
                    "upper_bound": round(upper_bound, 4),
                    "severity": "high" if (val < q1 - 3 * iqr or val > q3 + 3 * iqr) else "medium",
                    "direction": "above" if val > upper_bound else "below",
                })

        return anomalies

    def _deduplicate(self, anomalies):
        """Deduplicate anomalies flagged by multiple methods on the same date+column."""
        seen = {}
        for a in anomalies:
            key = (a["date"], a["column"])
            if key not in seen:
                seen[key] = a
            else:
                existing = seen[key]
                if a["severity"] == "high":
                    existing["severity"] = "high"
                existing["method"] += "+{}".format(a["method"])
        return list(seen.values())

    async def run(self):
        """Execute the anomaly detection workflow."""
        database = self._resolve_database()
        schema = self._resolve_schema()

        console.print("\n[bold]Anomaly Detector[/bold]")
        console.print("  Lookback:    {} days".format(self.lookback_days))
        console.print("  Sensitivity: {} (z > {})".format(self.sensitivity, self.z_threshold))
        console.print("  Schema:      {}.{}".format(database, schema))

        await self.setup()

        try:
            # Discover models
            models = await self._discover_models()
            if not models:
                console.print("[yellow]No models to analyze.[/yellow]")
                return []

            console.print("  Models:      {}\n".format(", ".join(models)))

            all_anomalies = []

            for model in models:
                console.print("\n[bold cyan]Analyzing:[/bold cyan] {}".format(model))

                # Get all columns
                columns = await self._get_table_columns(model)
                if not columns:
                    console.print("  [yellow]Could not read columns[/yellow]")
                    continue

                # Find numeric columns
                numeric_cols = self._find_numeric_columns(columns)
                if not numeric_cols:
                    console.print("  [yellow]No numeric columns found[/yellow]")
                    continue

                # Find date column
                date_col = self._find_date_column(columns)
                if not date_col:
                    console.print("  [yellow]No date column found, skipping[/yellow]")
                    continue

                console.print("  Date column: {}".format(date_col))
                console.print("  Numeric columns: {}".format(", ".join(numeric_cols)))

                # Get actual date range
                min_date, max_date, span = await self._get_date_range(model, date_col)
                if not max_date:
                    console.print("  [yellow]No date data found[/yellow]")
                    continue

                console.print("  Date range:  {} to {} ({} days)".format(min_date, max_date, span))

                # Adjust lookback if data span is shorter
                effective_lookback = min(self.lookback_days, int(span)) if span else self.lookback_days
                console.print("  Lookback:    {} days (from max date)".format(effective_lookback))

                model_anomalies = []

                for col in numeric_cols:
                    # Skip ID columns — no point detecting anomalies on surrogate keys
                    if col.lower().endswith(("_id", "_sk", "_pk")):
                        continue

                    console.print("  Checking: {}".format(col))

                    try:
                        daily_data = await self._get_daily_aggregates(
                            model, col, date_col, max_date
                        )
                        if not daily_data:
                            console.print("    [dim]No daily data[/dim]")
                            continue

                        console.print("    {} data points".format(len(daily_data)))

                        # Z-score detection
                        z_anomalies = self._detect_zscore_anomalies(daily_data, col)
                        model_anomalies.extend(z_anomalies)

                        # IQR detection
                        iqr_anomalies = self._detect_iqr_anomalies(daily_data, col)
                        model_anomalies.extend(iqr_anomalies)

                    except Exception as e:
                        console.print("    [red]Error: {}[/red]".format(e))

                if model_anomalies:
                    deduped = self._deduplicate(model_anomalies)
                    console.print("\n  [red]Found {} anomalies[/red]".format(len(deduped)))

                    # Print anomaly summary table
                    tbl = Table(title="{} anomalies".format(model), show_lines=True)
                    tbl.add_column("Date")
                    tbl.add_column("Column")
                    tbl.add_column("Value")
                    tbl.add_column("Method")
                    tbl.add_column("Severity")
                    for a in deduped[:20]:
                        tbl.add_row(
                            str(a["date"]),
                            a["column"],
                            str(a["value"]),
                            a["method"],
                            a["severity"],
                        )
                    console.print(tbl)

                    all_anomalies.append({
                        "model": model,
                        "date_column": date_col,
                        "date_range": {"min": str(min_date), "max": str(max_date)},
                        "anomalies": deduped,
                        "detected_at": datetime.utcnow().isoformat(),
                    })
                else:
                    console.print("  [green]No anomalies detected[/green]")

            # Summary
            total = sum(len(a["anomalies"]) for a in all_anomalies)
            console.print("\n[bold]Detection complete:[/bold] {} anomalies across {} models".format(
                total, len(all_anomalies)))

            self.results = all_anomalies
            Path("output").mkdir(exist_ok=True)
            timestamp = datetime.utcnow().strftime("%Y-%m-%d_%H%M%S")
            output_path = "output/anomalies_{}.json".format(timestamp)
            self.save_results(output_path)

            return all_anomalies

        finally:
            await self.teardown()


@click.command()
@click.option("--target", default="dev", help="dbt target environment")
@click.option("--layer", default=None, help="dbt layer to discover models from")
@click.option("--lookback-days", default=30, type=int, help="Days to look back")
@click.option("--sensitivity", default="medium", type=click.Choice(["low", "medium", "high"]))
@click.option("--models", default="", help="Comma-separated model names (overrides --layer)")
def main(target, layer, lookback_days, sensitivity, models):
    """Run the Anomaly Detector agent."""
    model_list = [m.strip() for m in models.split(",") if m.strip()]
    detector = AnomalyDetector(
        target=target,
        layer=layer,
        lookback_days=lookback_days,
        sensitivity=sensitivity,
        models=model_list if model_list else None,
    )
    asyncio.run(detector.run())


if __name__ == "__main__":
    main()
