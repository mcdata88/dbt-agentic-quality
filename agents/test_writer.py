"""
Test Writer Agent

Reads quality scan results and auto-generates dbt YAML tests
and custom SQL tests. Generates baseline tests (PK/FK coverage)
for ALL models, plus issue-specific tests for flagged columns.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path
from textwrap import dedent

import click
import yaml
from rich.console import Console
from rich.panel import Panel
from rich.syntax import Syntax

from agents.base_agent import BaseAgent

console = Console()

# Column name patterns for inferring primary keys and foreign keys
PK_SUFFIXES = ("_sk", "_pk")
PK_PATTERNS = ("_sk", "_pk")
FK_SUFFIX = "_id"
# Known FK -> parent model mappings for common Olist patterns
FK_MODEL_MAP = {
    "customer_id": {"to": "ref('stg_olist__customers')", "field": "customer_id"},
    "order_id": {"to": "ref('stg_olist__orders')", "field": "order_id"},
    "product_id": {"to": "ref('dim_products')", "field": "product_id"},
    "seller_id": {"to": "ref('stg_olist__sellers')", "field": "seller_id"},
    "order_item_id": None,  # Not a FK, part of composite grain
}


class TestWriter(BaseAgent):
    """
    Generates dbt tests from quality scan results.

    Two modes of generation:
    1. Baseline tests: PK/FK coverage for every scanned model (even with 0 issues)
    2. Issue tests: Targeted tests for columns flagged by the scanner
    """

    def __init__(
        self,
        target="dev",
        scan_results_path=None,
        auto_apply=False,
        dbt_project_dir="./dbt_project",
    ):
        super().__init__(target=target)
        self.scan_results_path = scan_results_path
        self.auto_apply = auto_apply
        self.dbt_project_dir = Path(dbt_project_dir)
        self.generated_tests = []

    def _load_scan_results(self):
        """Load scan results from JSON file."""
        if not self.scan_results_path:
            output_dir = Path("output")
            if not output_dir.exists():
                return []
            scan_files = sorted(output_dir.glob("scan_*.json"), reverse=True)
            if not scan_files:
                return []
            self.scan_results_path = str(scan_files[0])

        with open(self.scan_results_path) as f:
            return json.load(f)

    def _classify_column(self, col_name):
        """Classify a column as pk, fk, measure, or attribute."""
        name = col_name.lower()

        # Primary key: ends with _sk or _pk
        if name.endswith(("_sk", "_pk")):
            return "pk"

        # If column is literally "id", treat as PK
        if name == "id":
            return "pk"

        # Foreign key: ends with _id
        if name.endswith("_id"):
            return "fk"

        return "other"

    def _generate_baseline_tests(self, model, profile):
        """
        Generate baseline tests for a model based on column names and types.

        Rules:
        - PK columns (_sk, _pk): unique + not_null
        - FK columns (_id): not_null + relationships (if mapping known)
        - If no explicit PK found, infer from model name (e.g., order_id for fct_orders)
        """
        columns = profile.get("columns", [])
        if not columns:
            return []

        tests = []
        has_pk = False

        for col_info in columns:
            col_name = col_info.get("name", col_info.get("NAME", "")).lower()
            if not col_name:
                continue

            col_type = self._classify_column(col_name)

            if col_type == "pk":
                has_pk = True
                tests.append({"type": "unique", "column": col_name})
                tests.append({"type": "not_null", "column": col_name})

            elif col_type == "fk":
                tests.append({"type": "not_null", "column": col_name})

                # Add relationships test if we know the parent model
                fk_config = FK_MODEL_MAP.get(col_name)
                if fk_config is not None:
                    tests.append({
                        "type": "relationships",
                        "column": col_name,
                        "config": fk_config,
                    })

        # If no PK found, try to infer one from model name
        if not has_pk:
            col_names = [c.get("name", c.get("NAME", "")).lower() for c in columns]
            # e.g., model "fct_orders" -> look for "order_id"
            model_base = model.replace("fct_", "").replace("dim_", "").replace("mart_", "")
            # Try singular: "orders" -> "order_id"
            singular = model_base.rstrip("s")
            candidate = "{}_id".format(singular)
            if candidate in col_names:
                tests.append({"type": "unique", "column": candidate})

        return tests

    def _generate_issue_tests(self, issue):
        """Map a scan issue to test definitions."""
        tests = []
        issue_type = issue.get("type", "")
        column = issue.get("column", "")

        if issue_type == "null_rate_exceeded":
            null_rate = issue.get("value", 0)
            severity = "error" if null_rate < 0.01 else "warn"
            tests.append({
                "type": "not_null",
                "column": column,
                "config": {"severity": severity},
            })
            if null_rate >= 0.01:
                threshold = issue.get("threshold", 0.05)
                tests.append({
                    "type": "custom_sql",
                    "column": column,
                    "test_name": "null_rate__{}".format(column),
                    "sql": dedent("""\
                        -- Fail if null rate exceeds threshold
                        with validation as (
                            select
                                count(*) as total_rows,
                                sum(iff("{col}" is null, 1, 0)) as null_count,
                                round(null_count::float / nullif(total_rows, 0), 4) as null_rate
                            from {{{{ model }}}}
                        )
                        select *
                        from validation
                        where null_rate > {thresh}
                    """.format(col=column, thresh=threshold)),
                })

        elif issue_type == "cardinality_drift":
            tests.append({
                "type": "custom_sql",
                "column": column,
                "test_name": "cardinality_stable__{}".format(column),
                "sql": dedent("""\
                    with current_card as (
                        select count(distinct "{col}") as distinct_count
                        from {{{{ model }}}}
                    ),
                    baseline as (
                        select {baseline} as expected_count
                    )
                    select *
                    from current_card cross join baseline
                    where abs(distinct_count - expected_count)::float
                          / nullif(expected_count, 0) > {thresh}
                """.format(
                    col=column,
                    baseline=issue.get("baseline_cardinality", 100),
                    thresh=issue.get("threshold", 0.10),
                )),
            })

        elif issue_type == "referential_integrity":
            tests.append({
                "type": "relationships",
                "column": column,
                "config": {
                    "to": issue.get("parent_model", "ref('unknown')"),
                    "field": issue.get("parent_column", "id"),
                },
            })

        return tests

    def _merge_tests(self, baseline_tests, issue_tests):
        """Merge baseline and issue tests, deduplicating by (column, type)."""
        seen = set()
        merged = []

        # Issue tests take priority (they may have severity config)
        for t in issue_tests:
            key = (t["column"], t["type"])
            if key not in seen:
                seen.add(key)
                merged.append(t)

        # Add baseline tests that aren't already covered
        for t in baseline_tests:
            key = (t["column"], t["type"])
            if key not in seen:
                seen.add(key)
                merged.append(t)

        return merged

    def _generate_yaml_block(self, model, test_configs):
        """Generate a dbt YAML schema block for a model's tests."""
        columns = {}
        for tc in test_configs:
            if tc.get("type") == "custom_sql":
                continue

            col = tc["column"]
            if col not in columns:
                columns[col] = {"name": col, "tests": []}

            if tc["type"] == "not_null":
                if tc.get("config"):
                    test_entry = {"not_null": tc["config"]}
                else:
                    test_entry = "not_null"
                columns[col]["tests"].append(test_entry)
            elif tc["type"] == "unique":
                columns[col]["tests"].append("unique")
            elif tc["type"] == "relationships":
                columns[col]["tests"].append({"relationships": tc["config"]})
            elif tc["type"] == "accepted_values":
                columns[col]["tests"].append({"accepted_values": tc["config"]})

        if not columns:
            return None

        schema = {
            "version": 2,
            "models": [{
                "name": model,
                "columns": list(columns.values()),
            }],
        }
        return yaml.dump(schema, default_flow_style=False, sort_keys=False)

    def _generate_custom_sql_test(self, model, test_config):
        """Generate a custom SQL test file. Returns (filename, sql_content)."""
        test_name = test_config["test_name"]
        sql = test_config["sql"].replace(
            "{{ model }}", "{{{{ ref('{}') }}}}".format(model)
        )
        return "{}.sql".format(test_name), sql

    def _detect_layer(self, model):
        """Detect which layer a model belongs to based on prefix."""
        if model.startswith("stg_"):
            return "staging"
        elif model.startswith("int_"):
            return "intermediate"
        elif model.startswith(("fct_", "dim_", "mart_")):
            return "marts"
        return "marts"

    def _write_test_files(self, model, entries):
        """Write generated test files to the dbt project."""
        for entry in entries:
            if entry["model"] != model:
                continue

            if entry["type"] == "yaml_schema":
                layer = self._detect_layer(model)
                filepath = self.dbt_project_dir / "models" / layer / entry["filename"]
            else:
                filepath = self.dbt_project_dir / "tests" / "generated" / entry["filename"]

            filepath.parent.mkdir(parents=True, exist_ok=True)
            with open(filepath, "w") as f:
                f.write(entry["content"])
            console.print("  [green]Wrote:[/green] {}".format(filepath))

    async def run(self):
        """Execute the test generation workflow."""
        console.print("\n[bold]Test Writer Agent[/bold]\n")

        scan_results = self._load_scan_results()
        if not scan_results:
            console.print("[yellow]No scan results found. Run quality_scanner first.[/yellow]")
            return []

        console.print("Loaded {} model scans from {}".format(
            len(scan_results), self.scan_results_path))

        generated = []

        for scan in scan_results:
            model = scan["model"]
            issues = scan.get("issues", [])
            profile = scan.get("profile", {})

            # Skip invalid model names (junk from dbt_ls parsing)
            if not model.isidentifier():
                continue

            issue_count = len(issues)
            console.print("\n[bold cyan]Generating tests for:[/bold cyan] {} ({} issues)".format(
                model, issue_count))

            # Step 1: Generate baseline tests from column structure
            baseline_tests = self._generate_baseline_tests(model, profile)
            if baseline_tests:
                console.print("  Baseline: {} tests from column analysis".format(
                    len(baseline_tests)))

            # Step 2: Generate issue-driven tests
            issue_tests = []
            for issue in issues:
                issue_tests.extend(self._generate_issue_tests(issue))
            if issue_tests:
                console.print("  Issues:   {} tests from {} flagged columns".format(
                    len(issue_tests), issue_count))

            # Step 3: Merge and deduplicate
            all_tests = self._merge_tests(baseline_tests, issue_tests)
            if not all_tests:
                console.print("  [dim]No tests to generate (no columns in profile)[/dim]")
                continue

            console.print("  Total:    {} tests after dedup".format(len(all_tests)))

            # Step 4: Generate YAML schema block
            yaml_configs = [t for t in all_tests if t.get("type") != "custom_sql"]
            if yaml_configs:
                yaml_content = self._generate_yaml_block(model, yaml_configs)
                if yaml_content:
                    console.print(Panel(
                        Syntax(yaml_content, "yaml", theme="monokai"),
                        title="Schema tests: {}".format(model),
                    ))
                    generated.append({
                        "model": model,
                        "type": "yaml_schema",
                        "filename": "_{}_tests.yml".format(model),
                        "content": yaml_content,
                    })

            # Step 5: Generate custom SQL tests
            sql_configs = [t for t in all_tests if t.get("type") == "custom_sql"]
            for tc in sql_configs:
                filename, sql_content = self._generate_custom_sql_test(model, tc)
                console.print(Panel(
                    Syntax(sql_content, "sql", theme="monokai"),
                    title="SQL test: {}".format(filename),
                ))
                generated.append({
                    "model": model,
                    "type": "custom_sql",
                    "filename": filename,
                    "content": sql_content,
                })

            # Step 6: Write files if auto-apply
            if self.auto_apply:
                self._write_test_files(model, generated)

        # Summary
        yaml_count = sum(1 for g in generated if g["type"] == "yaml_schema")
        sql_count = sum(1 for g in generated if g["type"] == "custom_sql")
        console.print("\n[bold green]Generated {} test files[/bold green] ({} YAML, {} SQL)".format(
            len(generated), yaml_count, sql_count))

        if not self.auto_apply and generated:
            console.print("[dim]Run with --auto-apply to write files to dbt project[/dim]")

        self.results = generated
        Path("output").mkdir(exist_ok=True)
        timestamp = datetime.utcnow().strftime("%Y-%m-%d_%H%M%S")
        output_path = "output/tests_{}.json".format(timestamp)
        self.save_results(output_path)

        return generated


@click.command()
@click.option("--target", default="dev", help="dbt target environment")
@click.option("--scan-results", default=None, help="Path to scan results JSON")
@click.option("--auto-apply", is_flag=True, help="Write tests to dbt project")
@click.option("--dbt-project-dir", default="./dbt_project", help="dbt project directory")
def main(target, scan_results, auto_apply, dbt_project_dir):
    """Run the Test Writer agent."""
    writer = TestWriter(
        target=target,
        scan_results_path=scan_results,
        auto_apply=auto_apply,
        dbt_project_dir=dbt_project_dir,
    )
    asyncio.run(writer.run())


if __name__ == "__main__":
    main()
