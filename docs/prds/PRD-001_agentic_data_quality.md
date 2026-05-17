# PRD-001: Agentic Data Quality Framework

**Product:** dbt-agentic-quality
**Author:** Martez
**Status:** Draft
**Created:** 2026-05-16
**Last Updated:** 2026-05-16

---

## 1. Overview

### 1.1 Problem Statement

Data teams spend significant manual effort monitoring data quality, writing dbt tests reactively (after issues reach stakeholders), and investigating anomalies across their warehouse. The typical workflow is: someone notices bad data in a dashboard → files a ticket → an analytics engineer manually profiles the table → writes a test to prevent recurrence. This is slow, incomplete, and doesn't scale.

### 1.2 Proposed Solution

An agentic data quality framework that uses AI agents — orchestrated through the Model Context Protocol (MCP) — to continuously scan, test, and remediate data quality issues across a Snowflake + dbt analytics stack. The agents operate autonomously on configurable schedules but require human approval for any write operations.

### 1.3 Target Users

- Analytics engineers managing dbt projects against Snowflake
- Data platform teams responsible for data quality SLAs
- Individual contributors using Cursor IDE for daily development

### 1.4 Success Criteria

| Metric | Target | Measurement |
|--------|--------|-------------|
| Test coverage | 100% of primary keys, 80% of foreign keys, 60% of business-critical columns have at least one test | `dbt_meta_testing` or custom coverage query against manifest |
| Mean time to detect (MTTD) | < 6 hours from data load to quality issue flagged | Timestamp delta between source freshness and anomaly detection alert |
| Mean time to test (MTTT) | < 30 minutes from issue detection to test PR opened | Elapsed time from scanner output to test_writer commit |
| False positive rate | < 15% of flagged anomalies are non-issues | Manual review of anomaly detector output over 30-day window |
| Agent autonomy | Agents complete scan-to-suggestion workflow without human intervention | End-to-end run success rate on nightly schedule |

---

## 2. Architecture

### 2.1 System Components

```
┌─────────────┐     ┌──────────────────┐     ┌─────────────────┐
│   Cursor     │────▶│  MCP Server      │────▶│   dbt Core      │
│  (AI IDE)    │     │  (Node.js)       │     │  (Transform)    │
└─────────────┘     └──────────────────┘     └────────┬────────┘
       │                     │                        │
       │              ┌──────┴──────┐                 │
       │              │   Agents    │                 ▼
       │              │  (Python)   │          ┌───────────┐
       │              │             │◀────────▶│ Snowflake │
       │              └─────────────┘          └───────────┘
       │                                            │
       └──────────────────────────┐                 ▼
                                  │          ┌───────────┐
                                  └─────────▶│   Omni    │
                                             │   (BI)    │
                                             └───────────┘
```

### 2.2 Component Responsibilities

**MCP Server (Node.js):** Single interface layer exposing dbt operations and Snowflake queries as MCP tools. Enforces read-only SQL policy. Consumable by Cursor, Claude Desktop, or Python agents via stdio or HTTP/SSE transport.

**Python Agents:** Four autonomous agents (Quality Scanner, Test Writer, Anomaly Detector, Remediation Agent) that chain MCP tool calls with Claude reasoning to execute multi-step workflows.

**dbt Project:** Houses transformation logic, test definitions (YAML schema + custom SQL), and data quality models that persist scan results to Snowflake.

**Snowflake:** Source of truth for all data. Agents query it read-only. Quality results written back to a `DATA_QUALITY` schema for Omni dashboarding.

**Omni:** BI layer surfacing quality scorecards, freshness heatmaps, and anomaly feeds to stakeholders.

**Cursor:** AI-powered IDE providing conversational access to the full toolchain. The `.cursor/rules.md` file encodes project conventions so Cursor's AI can orchestrate agents contextually.

### 2.3 Data Flow

1. Source data lands in Snowflake (RAW schema)
2. dbt transforms RAW → STAGING → INTERMEDIATE → MARTS
3. Quality Scanner profiles MARTS/STAGING tables via MCP → Snowflake
4. Scanner outputs findings to JSON + Snowflake DATA_QUALITY schema
5. Test Writer reads findings, generates dbt tests, opens PR or writes files
6. Anomaly Detector runs statistical checks on numeric columns over time
7. Remediation Agent proposes fixes for detected issues
8. Omni reads DATA_QUALITY schema and renders dashboards
9. Cursor provides interactive access to all of the above

---

## 3. Functional Requirements

### 3.1 MCP Server

#### 3.1.1 dbt Tools

| ID | Tool | Input | Output | Priority |
|----|------|-------|--------|----------|
| MCP-D1 | `dbt_run` | Optional selector string | Build log, success/fail status | P0 |
| MCP-D2 | `dbt_test` | Optional selector string | Test results with pass/fail/warn per test | P0 |
| MCP-D3 | `dbt_compile` | Model name | Rendered SQL | P1 |
| MCP-D4 | `dbt_ls` | Resource type, optional selector | List of matching resources | P0 |
| MCP-D5 | `dbt_generate_docs` | None | Docs generation log | P2 |
| MCP-D6 | `dbt_parse_manifest` | Optional model name filter | Model metadata from manifest.json | P1 |

#### 3.1.2 Snowflake Tools

| ID | Tool | Input | Output | Priority |
|----|------|-------|--------|----------|
| MCP-S1 | `sf_query` | SQL string (SELECT/WITH/SHOW/DESCRIBE only) | JSON result set (max 500 rows) | P0 |
| MCP-S2 | `sf_profile_table` | database, schema, table | Row count, column types, null counts, distinct counts | P0 |
| MCP-S3 | `sf_schema_inspect` | database, schema | List of tables/views with row counts and last_altered | P1 |
| MCP-S4 | `sf_freshness_check` | database, schema, table, timestamp_column, sla_hours | Latest timestamp, hours since update, PASS/FAIL status | P0 |
| MCP-S5 | `sf_row_count_history` | database, schema, table, lookback_days | Daily row counts for drift detection | P2 |

#### 3.1.3 Quality Tools

| ID | Tool | Input | Output | Priority |
|----|------|-------|--------|----------|
| MCP-Q1 | `qa_null_scan` | database, schema, table, threshold | Per-column null rates, flagged columns above threshold | P0 |
| MCP-Q2 | `qa_distribution_check` | database, schema, table, column | Min, max, mean, median, stddev, percentiles | P1 |
| MCP-Q3 | `qa_referential_check` | parent table, child table, key column | Orphan count, orphan percentage | P1 |
| MCP-Q4 | `qa_generate_test` | model, column, test_type, config | dbt YAML test block | P0 |
| MCP-Q5 | `qa_score_model` | model, database, schema | Composite quality score (0-100), letter grade | P1 |

#### 3.1.4 Security Requirements

- All SQL execution is read-only. The MCP server rejects any query not starting with SELECT, WITH, SHOW, or DESCRIBE.
- Snowflake credentials are passed via environment variables, never hardcoded or logged.
- Write operations (file creation, schema changes) require explicit user confirmation via the agent's approval workflow.

#### 3.1.5 MCP Prompt Templates

| ID | Prompt | Parameters | Purpose |
|----|--------|------------|---------|
| MCP-P1 | `quality_scan` | layer (default: marts) | Full quality scan workflow instructions |
| MCP-P2 | `anomaly_investigation` | model, column | Anomaly investigation workflow instructions |

### 3.2 Quality Scanner Agent

#### 3.2.1 Inputs

- Target dbt environment (dev, staging, prod)
- Layer to scan (staging, intermediate, marts, or specific path like `marts.core`)
- Null rate threshold (default: 0.05)
- Freshness SLA in hours (default: 24)
- Cardinality drift percentage (default: 0.10)

#### 3.2.2 Workflow

1. Call `dbt_ls` to enumerate models in the target layer
2. For each model, call `sf_profile_table` to collect column statistics
3. Call `qa_null_scan` to identify columns exceeding the null threshold
4. Evaluate cardinality drift against historical baselines (when available)
5. Check freshness SLA for source tables with timestamp columns
6. Aggregate findings into a structured JSON output
7. Print a Rich table summarizing Model → Column → Issue → Severity
8. Save results to `output/scan_<timestamp>.json`

#### 3.2.3 Outputs

```json
{
  "model": "mart_order_revenue",
  "layer": "marts.core",
  "scanned_at": "2026-05-16T18:32:38Z",
  "profile": {
    "table": "OLIST_ANALYTICS.DEV_MCDATA88_CORE.MART_ORDER_REVENUE",
    "row_count": 99441,
    "columns": [...]
  },
  "null_scan": {
    "total_rows": 99441,
    "threshold": 0.05,
    "flagged_columns": [],
    "passed": true
  },
  "issues": []
}
```

#### 3.2.4 Schema Awareness

The scanner must resolve the correct Snowflake schema for each dbt layer. dbt's custom schema naming creates schemas like `DEV_MCDATA88_STAGING`, `DEV_MCDATA88_CORE`, etc. The agent config maps layers to schemas:

```yaml
schema_map:
  staging: DEV_MCDATA88_STAGING
  intermediate: DEV_MCDATA88_INTERMEDIATE
  marts.core: DEV_MCDATA88_CORE
  marts.marketing: DEV_MCDATA88_MARKETING
```

**P0 requirement:** Scanner must look up the correct schema per model rather than using a single hardcoded schema.

### 3.3 Test Writer Agent

#### 3.3.1 Inputs

- Path to scan results JSON (or auto-detect latest in `output/`)
- Auto-apply flag (default: false — suggest only)
- dbt project directory

#### 3.3.2 Workflow

1. Load scan results from JSON
2. For each model with issues, determine appropriate test types:
   - Null rate exceeded → `not_null` (warn or error severity) + custom `null_rate_below_threshold`
   - Cardinality drift → custom `cardinality_stable` test
   - Freshness violation → source freshness config in `sources.yml`
   - Referential integrity → `relationships` test
3. Use Claude to suggest additional tests based on issue patterns and column semantics
4. Generate dbt YAML schema blocks for standard tests
5. Generate custom SQL test files for complex validations
6. Display generated tests with Rich syntax highlighting
7. If auto-apply: write files to dbt project, creating backups of modified files
8. Save all generated tests to `output/tests_<timestamp>.json`

#### 3.3.3 Test Generation Rules

| Issue Type | Generated Test | Severity | File Location |
|-----------|---------------|----------|---------------|
| null_rate < 1% | `not_null` (error) | P0 | `_<layer>__models.yml` |
| null_rate 1-5% | `not_null` (warn) + custom threshold | P1 | YAML + `tests/generated/` |
| null_rate > 5% | custom `null_rate_below_threshold` | P0 | YAML + `tests/generated/` |
| cardinality drift | custom `cardinality_stable` | P1 | `tests/generated/` |
| freshness violation | source freshness config | P0 | `sources.yml` |
| referential integrity | `relationships` | P1 | `_<layer>__models.yml` |

#### 3.3.4 AI-Enhanced Suggestions

The Test Writer calls Claude to analyze the pattern of issues across a model and suggest up to 3 additional tests that the rule-based system wouldn't generate. Examples: `expression_is_true` for derived column logic, `equal_rowcount` for join integrity, `accepted_values` inferred from actual distinct values.

### 3.4 Anomaly Detector Agent

#### 3.4.1 Inputs

- Target dbt environment
- Lookback window in days (default: 30)
- Sensitivity level: low (z > 3.0), medium (z > 2.0), high (z > 1.5)
- List of model names to analyze
- Date column candidates (ordered preference: `created_at`, `updated_at`, `loaded_at`, `event_timestamp`)

#### 3.4.2 Detection Methods

**Z-Score:** For each numeric column, compute daily aggregates over the lookback window. Flag any day where the average value falls outside `mean ± (z_threshold × std)`.

**IQR (Interquartile Range):** Compute Q1, Q3, IQR. Flag values below `Q1 - 1.5×IQR` or above `Q3 + 1.5×IQR`. Severe if beyond `3×IQR`.

**Isolation Forest (P2):** Fit a `sklearn.ensemble.IsolationForest` on daily aggregate features (row_count, avg, min, max, null_count) to detect multivariate anomalies.

#### 3.4.3 Outputs

```json
{
  "model": "fct_order_items",
  "anomalies": [
    {
      "date": "2026-05-10",
      "column": "item_price",
      "method": "z_score+iqr",
      "value": 245.67,
      "z_score": 2.85,
      "severity": "medium",
      "direction": "above"
    }
  ],
  "analysis": "Claude's interpretation of the anomaly and root-cause hypotheses",
  "detected_at": "2026-05-16T18:00:00Z"
}
```

#### 3.4.4 Deduplication

When multiple methods flag the same (date, column) pair, merge into a single anomaly record. Keep the highest severity. Concatenate method names (e.g., `z_score+iqr`).

### 3.5 Remediation Agent

#### 3.5.1 Modes

- **Suggest** (default): Generate fix proposals as structured JSON + displayed code. No files modified.
- **Apply**: Write fixes after per-fix user confirmation (unless `require_approval: false`). Maximum of `max_auto_fixes_per_run` writes per execution (default: 5).

#### 3.5.2 Fix Types

| Fix Type | Description | Risk Level |
|----------|-------------|------------|
| `schema_test` | Add/modify dbt YAML tests | Low |
| `dbt_config` | Change materialization, tags, or model config | Low |
| `sql_patch` | Modify model SQL (add coalesce, cast, filter) | Medium |
| `source_config` | Update source freshness or schema config | Low |
| `model_refactor` | Restructure CTE logic, change join types | High |

#### 3.5.3 Safety

- All write operations create `.bak` backups before modifying
- High-risk fixes (`model_refactor`) always require approval regardless of config
- Maximum auto-fix cap prevents runaway modifications
- Agent never drops tables, alters schemas, or modifies production data

### 3.6 Cursor Integration

#### 3.6.1 Rules File (`.cursor/rules.md`)

Defines project conventions for Cursor's AI:
- dbt naming conventions (staging → intermediate → marts, prefix rules)
- SQL style (Snowflake dialect, CTEs, trailing commas, lowercase keywords)
- Testing philosophy (every PK gets unique + not_null, every FK gets relationships)
- Agent invocation patterns (how to scan, write tests, investigate anomalies)
- Safety boundaries (read-only by default, confirmation for writes)

#### 3.6.2 MCP Connection (`.cursor/mcp.json`)

Configures Cursor to connect to the MCP server via stdio, with all Snowflake credentials passed as environment variables.

#### 3.6.3 Expected Interactions

| User Says | Cursor Does |
|-----------|-------------|
| "Scan my marts for quality issues" | Invokes `dbt_ls` + `sf_profile_table` + `qa_null_scan` per model |
| "Write tests for columns with >5% nulls" | Runs scanner, generates YAML, shows diff |
| "Show freshness SLA status" | Calls `sf_freshness_check` for each source |
| "Why did total_amount spike yesterday?" | Queries daily aggregates, computes z-scores, suggests root causes |
| "Fix the schema drift in stg_payments" | Proposes migration SQL, asks for confirmation |
| "What's the quality score for fct_order_items?" | Calls `qa_score_model`, returns composite score |

### 3.7 Omni Integration

#### 3.7.1 Dashboard: Data Quality Scorecard

| Tile | Type | Query Source |
|------|------|-------------|
| Overall Quality Score | KPI card | `qa_model_scores` — 7-day avg composite |
| Test Pass Rate (7d) | KPI card | `qa_test_results_history` — pass/total |
| Active Anomalies | KPI card | `qa_anomalies` — unresolved count |
| Sources Within SLA | KPI card | `qa_freshness_sla` — pass percentage |
| Quality Score Trend | Line chart | `qa_model_scores` — daily by layer |
| Test Results by Day | Stacked bar | `qa_test_results_history` — by status |
| Flagged Columns | Table | `qa_flagged_columns` — detail list |
| Freshness Heatmap | Heatmap | `qa_freshness_sla_history` — by table × date |

#### 3.7.2 Explore: Quality Metrics

Self-service explore joining `qa_column_quality_scores` with `qa_test_results_history` and `qa_freshness_sla`. Dimensions: database, schema, table, column, data_type, check_date. Measures: total_checks, avg_null_rate, test_pass_rate, anomaly_count.

### 3.8 dbt Data Quality Models

| Model | Materialization | Purpose |
|-------|----------------|---------|
| `qa_column_quality_scores` | Incremental | Daily column-level quality metrics |
| `qa_test_results_history` | Incremental | Historical dbt test pass/fail/warn records |
| `qa_freshness_sla` | Table | Current freshness status per source |

All models live in the `DATA_QUALITY` schema with the `quality` and `monitoring` tags.

---

## 4. Non-Functional Requirements

### 4.1 Performance

- Full marts scan (4 models × 100K rows) completes in < 2 minutes
- Anomaly detection over 30-day window completes in < 5 minutes per model
- MCP tool response time < 10 seconds per call (excluding dbt build)

### 4.2 Reliability

- Agents handle Snowflake connection failures gracefully with retry logic
- Partial scan failures (individual model errors) don't abort the full run
- Results are persisted to JSON even if downstream steps fail

### 4.3 Security

- No credentials in code, logs, or output files
- Snowflake access is read-only via MCP (enforced at tool level)
- Write operations require explicit user confirmation
- `.env` file is gitignored

### 4.4 Observability

- All agent runs produce structured JSON output in `output/`
- Rich console output with color-coded severity for interactive use
- GitHub Actions artifacts retained for 30 days
- Slack notifications on scan completion, anomaly detection, and test failures

---

## 5. CI/CD

### 5.1 PR Checks (`ci.yml`)

Triggered on PRs to `main` that touch `dbt_project/`, `agents/`, or `mcp_server/`:

1. `sqlfluff lint` on modified SQL files (Snowflake dialect)
2. `dbt build --select state:modified+` against a CI-specific schema (`CI_PR_<number>`)
3. `pytest agents/` for agent unit tests

### 5.2 Nightly Scan (`data_quality_scan.yml`)

Runs daily at 6:00 AM UTC:

1. `dbt test --target prod` — run all existing tests
2. Quality Scanner — full marts scan at 5% threshold
3. Anomaly Detector — 30-day lookback, medium sensitivity
4. Test Writer — generate suggestions (no auto-apply in prod)
5. Upload results as GitHub Actions artifacts
6. Post summary to Slack

---

## 6. Configuration

### 6.1 Agent Config (`config/agent_config.yml`)

```yaml
snowflake:
  database: OLIST_ANALYTICS
  schema: DEV_MCDATA88_CORE
  role: DBT_ROLE
  warehouse: DBT_WH

quality_scanner:
  null_threshold: 0.05
  freshness_sla_hours: 24
  cardinality_drift_pct: 0.10
  layers: [staging, intermediate, marts]

anomaly_detector:
  lookback_days: 30
  sensitivity: medium
  methods: [z_score, iqr]

test_writer:
  auto_apply: false

remediation:
  mode: suggest
  require_approval: true
  max_auto_fixes_per_run: 5
```

### 6.2 Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `SNOWFLAKE_ACCOUNT` | Yes | Snowflake account identifier |
| `SNOWFLAKE_USER` | Yes | Snowflake username |
| `SNOWFLAKE_PASSWORD` | Yes | Snowflake password |
| `SNOWFLAKE_ROLE` | No | Default: `DBT_ROLE` |
| `SNOWFLAKE_WAREHOUSE` | No | Default: `DBT_WH` |
| `SNOWFLAKE_DATABASE` | No | Default: `ANALYTICS` |
| `ANTHROPIC_API_KEY` | Yes | For Claude-powered reasoning |
| `DBT_PROJECT_DIR` | No | Default: `./dbt_project` |
| `DBT_PROFILES_DIR` | No | Default: `~/.dbt` |
| `SLACK_WEBHOOK_URL` | No | Slack notifications |

---

## 7. Milestones

### v0.1 — Foundation (Current)

- [x] MCP server with dbt and Snowflake tools
- [x] Quality Scanner agent (null scan, profiling)
- [x] Test Writer agent (issue-driven generation)
- [x] Anomaly Detector agent (z-score, IQR)
- [x] Remediation Agent (suggest mode)
- [x] Cursor integration (rules.md, mcp.json)
- [x] CI/CD workflows
- [x] Omni dashboard definition

### v0.2 — Schema Awareness & Robustness

- [ ] Schema-aware scanning (resolve correct schema per dbt layer)
- [ ] Fix dbt_ls output parsing (filter log lines from model names)
- [ ] Baseline test generation (PK/FK tests even with 0 issues)
- [ ] Retry logic for Snowflake connection failures
- [ ] Agent unit tests with mocked MCP responses

### v0.3 — Advanced Detection

- [ ] Cardinality drift detection with historical baselines
- [ ] Isolation forest multivariate anomaly detection
- [ ] Distribution shift detection (KS test, chi-squared)
- [ ] Cross-model reconciliation checks (e.g., fact vs mart totals)
- [ ] Schema drift detection (new/dropped/renamed columns)

### v0.4 — Write Path & Automation

- [ ] Test Writer auto-apply with git branch + PR creation
- [ ] Remediation Agent apply mode with rollback support
- [ ] Slack interactive notifications (approve/reject fixes)
- [ ] Quality score tracking over time in Snowflake
- [ ] Omni dashboard live with real data

### v1.0 — Production Ready

- [ ] Elementary integration for out-of-the-box monitoring
- [ ] dbt_expectations integration for distribution tests
- [ ] Multi-project support (scan multiple dbt projects)
- [ ] SSO/OAuth Snowflake authentication
- [ ] Rate limiting and cost controls for Anthropic API usage
- [ ] Documentation site (MkDocs or similar)

---

## 8. Known Limitations

1. **dbt_ls output parsing:** Log lines from dbt (timestamps, version info) are parsed as model names, producing junk entries like "21" and "2". Requires filtering by line format (must contain 3+ dot-separated segments matching `project.path.model`).

2. **Single schema config:** The agent config uses one hardcoded schema. Staging models live in `DEV_MCDATA88_STAGING` but the scanner looks in `DEV_MCDATA88_CORE`, causing "table does not exist" errors for non-marts scans.

3. **Python 3.9 compatibility:** Some deprecation warnings from `snowflake-connector-python` and `boto3` on Python 3.9. Recommend Python 3.11+ for clean execution.

4. **MCP transport:** Current agent implementation uses direct Snowflake connector calls rather than the full MCP JSON-RPC protocol over stdio. Production deployment should use proper MCP client SDK.

5. **No historical baselines:** Cardinality drift and volume anomaly detection require stored baselines from prior runs. Currently no persistence layer for historical profiles.

---

## 9. Appendix

### 9.1 Glossary

| Term | Definition |
|------|-----------|
| MCP | Model Context Protocol — open standard for AI tool invocation |
| dbt | Data build tool — SQL transformation framework |
| Null rate | Percentage of null values in a column (0.0 = no nulls, 1.0 = all nulls) |
| Cardinality | Count of distinct values in a column |
| Freshness SLA | Maximum allowed hours between the latest record timestamp and current time |
| Z-score | Number of standard deviations a value is from the mean |
| IQR | Interquartile range (Q3 - Q1), used for outlier detection |
| Composite score | Weighted combination of test coverage (40%) and null completeness (60%) |

### 9.2 Related Documents

- `docs/architecture/adr-001-mcp-design.md` — Architecture decision record for MCP
- `docs/prds/` — PRD directory (this document)
- `.cursor/rules.md` — Cursor AI conventions and agent workflows
- `config/agent_config.yml` — Runtime configuration
