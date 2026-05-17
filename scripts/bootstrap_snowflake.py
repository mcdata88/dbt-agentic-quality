"""
Bootstrap Snowflake schemas and roles for the agentic quality pipeline.

Creates the necessary databases, schemas, roles, and warehouses
required by the dbt project and quality agents.

Usage:
    python scripts/bootstrap_snowflake.py
"""

import os
import sys

import snowflake.connector
from rich.console import Console

console = Console()


SETUP_STATEMENTS = [
    # -- Role --
    "CREATE ROLE IF NOT EXISTS DBT_ROLE",
    "GRANT ROLE DBT_ROLE TO ROLE SYSADMIN",

    # -- Warehouse --
    """CREATE WAREHOUSE IF NOT EXISTS DBT_WH
       WITH WAREHOUSE_SIZE = 'X-SMALL'
       AUTO_SUSPEND = 60
       AUTO_RESUME = TRUE
       INITIALLY_SUSPENDED = TRUE""",
    "GRANT USAGE ON WAREHOUSE DBT_WH TO ROLE DBT_ROLE",

    # -- Database --
    "CREATE DATABASE IF NOT EXISTS ANALYTICS",
    "GRANT USAGE ON DATABASE ANALYTICS TO ROLE DBT_ROLE",
    "GRANT CREATE SCHEMA ON DATABASE ANALYTICS TO ROLE DBT_ROLE",

    # -- Schemas --
    "CREATE SCHEMA IF NOT EXISTS ANALYTICS.RAW",
    "CREATE SCHEMA IF NOT EXISTS ANALYTICS.STAGING",
    "CREATE SCHEMA IF NOT EXISTS ANALYTICS.INTERMEDIATE",
    "CREATE SCHEMA IF NOT EXISTS ANALYTICS.CORE",
    "CREATE SCHEMA IF NOT EXISTS ANALYTICS.DATA_QUALITY",
    "CREATE SCHEMA IF NOT EXISTS ANALYTICS.DEV",

    # -- Schema grants --
    "GRANT ALL ON SCHEMA ANALYTICS.RAW TO ROLE DBT_ROLE",
    "GRANT ALL ON SCHEMA ANALYTICS.STAGING TO ROLE DBT_ROLE",
    "GRANT ALL ON SCHEMA ANALYTICS.INTERMEDIATE TO ROLE DBT_ROLE",
    "GRANT ALL ON SCHEMA ANALYTICS.CORE TO ROLE DBT_ROLE",
    "GRANT ALL ON SCHEMA ANALYTICS.DATA_QUALITY TO ROLE DBT_ROLE",
    "GRANT ALL ON SCHEMA ANALYTICS.DEV TO ROLE DBT_ROLE",

    # -- Future grants --
    "GRANT SELECT ON ALL TABLES IN SCHEMA ANALYTICS.RAW TO ROLE DBT_ROLE",
    "GRANT SELECT ON FUTURE TABLES IN SCHEMA ANALYTICS.RAW TO ROLE DBT_ROLE",

    # -- Quality metadata table --
    """CREATE TABLE IF NOT EXISTS ANALYTICS.DATA_QUALITY.DBT_TEST_RESULTS (
        test_unique_id VARCHAR(500),
        test_name VARCHAR(500),
        model_name VARCHAR(500),
        column_name VARCHAR(500),
        test_type VARCHAR(100),
        status VARCHAR(20),
        failures INTEGER,
        execution_time_ms INTEGER,
        executed_at TIMESTAMP_NTZ,
        target_name VARCHAR(100),
        loaded_at TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
    )""",
]


def main():
    console.print("[bold]Bootstrapping Snowflake for dbt-agentic-quality[/bold]\n")

    conn_params = {
        "account": os.environ.get("SNOWFLAKE_ACCOUNT"),
        "user": os.environ.get("SNOWFLAKE_USER"),
        "password": os.environ.get("SNOWFLAKE_PASSWORD"),
        "role": "ACCOUNTADMIN",  # Need admin for setup
    }

    if not conn_params["account"]:
        console.print("[red]Set SNOWFLAKE_ACCOUNT, SNOWFLAKE_USER, SNOWFLAKE_PASSWORD env vars[/red]")
        sys.exit(1)

    conn = snowflake.connector.connect(**conn_params)
    cur = conn.cursor()

    try:
        for stmt in SETUP_STATEMENTS:
            label = stmt.strip().split("\n")[0][:60]
            try:
                cur.execute(stmt)
                console.print(f"  [green]✓[/green] {label}")
            except Exception as e:
                console.print(f"  [red]✗[/red] {label}: {e}")
    finally:
        cur.close()
        conn.close()

    console.print("\n[bold green]Bootstrap complete![/bold green]")
    console.print("Next: copy config/profiles.example.yml to ~/.dbt/profiles.yml and fill in credentials.")


if __name__ == "__main__":
    main()
