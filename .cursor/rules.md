# Cursor Rules — dbt Agentic Quality

## Project Context

This is an **agentic data quality** framework. You have access to an MCP server
(`dbt-quality`) that exposes tools for running dbt commands and querying Snowflake.
Use these tools proactively when the user asks about data quality, tests, or model health.

## Conventions

### dbt
- Models follow `staging → intermediate → marts` layering.
- Staging models are 1:1 with sources; prefixed `stg_<source>__<entity>`.
- Intermediate models join/filter staging; prefixed `int_<domain>__<purpose>`.
- Marts are analytics-ready; prefixed `fct_` (facts) or `dim_` (dimensions).
- Data quality models live in `models/data_quality/`; prefixed `qa_`.
- All models must have a YAML schema file with column descriptions and at least one test.

### Testing Philosophy
- Every primary key: `unique` + `not_null`.
- Every foreign key: `relationships` test.
- Columns with known domains: `accepted_values`.
- Numeric columns in marts: custom range tests or anomaly-detection SQL tests.
- Never ship a model without tests — use the Test Writer agent if needed.

### SQL Style
- Snowflake SQL dialect. Use `iff()` not `if()`, `listagg()` not `string_agg()`.
- CTEs over subqueries. Final CTE named `final`.
- Lowercase keywords. Trailing commas.
- `datediff('day', start, end)` for date math.

## Agent Workflows

When the user asks you to **scan for quality issues**:
1. Call `dbt_ls` to list models in the target layer.
2. For each model, call `sf_profile_table` to get column stats.
3. Evaluate null rates, cardinality, freshness against thresholds.
4. Summarize findings in a table and offer to generate tests.

When the user asks you to **write tests**:
1. Review the scan results or profile the relevant model.
2. Generate dbt YAML test blocks for flagged columns.
3. Show the YAML diff and ask for confirmation before writing.

When the user asks you to **investigate an anomaly**:
1. Call `sf_query` to pull recent values for the column.
2. Compute z-scores or IQR bounds over a 30-day window.
3. Identify specific rows/dates contributing to the anomaly.
4. Suggest root-cause hypotheses.

When the user asks about **freshness or SLA**:
1. Call `sf_freshness_check` for the relevant source.
2. Compare against the SLA defined in `sources.yml`.
3. Report status and suggest remediation if stale.

## Safety

- All Snowflake queries via MCP are **read-only** by default.
- Write operations (schema changes, test file creation) require explicit user confirmation.
- Never drop tables, schemas, or alter production data.
