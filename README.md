# dbt-agentic-quality

**Agentic Data Quality Workflows powered by Snowflake, dbt, MCP, Omni, and Cursor**

An open-source framework that uses AI agents — orchestrated through the Model Context Protocol (MCP) — to continuously monitor, test, and remediate data quality issues across your analytics stack.

---

## Architecture

```
┌─────────────┐     ┌──────────────────┐     ┌─────────────────┐
│   Cursor     │────▶│  MCP Protocol    │────▶│   dbt Core      │
│  (AI IDE)    │     │  (Tool Server)   │     │  (Transform)    │
└─────────────┘     └──────────────────┘     └────────┬────────┘
       │                     │                        │
       │              ┌──────┴──────┐                 │
       │              │   Agents    │                 ▼
       │              │ ┌─────────┐ │          ┌───────────┐
       │              │ │ Quality │ │          │ Snowflake │
       │              │ │ Scanner │ │◀────────▶│ (Storage) │
       │              │ ├─────────┤ │          └───────────┘
       │              │ │ Test    │ │                │
       │              │ │ Writer  │ │                │
       │              │ ├─────────┤ │                ▼
       │              │ │ Anomaly │ │          ┌───────────┐
       │              │ │Detector │ │          │   Omni    │
       │              │ └─────────┘ │          │   (BI)    │
       │              └─────────────┘          └───────────┘
       │                                            │
       └────────────────────────────────────────────┘
                    Feedback Loop
```

### How It Works

1. **Cursor** provides the AI-powered IDE where you interact with agents conversationally
2. **MCP Server** exposes dbt and Snowflake operations as tools the AI can invoke
3. **Agents** (Python) execute multi-step data quality workflows autonomously
4. **dbt** manages transformations, tests, and documentation against **Snowflake**
5. **Omni** surfaces data quality dashboards and alerts to stakeholders

---

## Quick Start

### Prerequisites

- Python 3.11+
- Node.js 18+ (for MCP server)
- Snowflake account with `ACCOUNTADMIN` or a role with schema-creation privileges
- dbt Core 1.8+ (`pip install dbt-snowflake`)
- Cursor IDE (with MCP support enabled)
- Omni account (for dashboarding; optional for core workflows)

### 1. Clone and Install

```bash
git clone https://github.com/your-org/dbt-agentic-quality.git
cd dbt-agentic-quality

# Python dependencies (agents + dbt)
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# MCP server dependencies
cd mcp_server && npm install && cd ..
```

### 2. Configure Snowflake

Copy and fill in your Snowflake credentials:

```bash
cp config/profiles.example.yml ~/.dbt/profiles.yml
# Edit with your Snowflake account, role, warehouse, database
```

Then bootstrap the data-quality schemas:

```bash
python scripts/bootstrap_snowflake.py
```

### 3. Start the MCP Server

```bash
cd mcp_server
node server.js
# → MCP server listening on stdio (for Cursor) or port 3100 (HTTP/SSE)
```

### 4. Connect Cursor

Add the MCP server to your Cursor configuration (see `.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "dbt-quality": {
      "command": "node",
      "args": ["./mcp_server/server.js"],
      "env": {
        "SNOWFLAKE_ACCOUNT": "${SNOWFLAKE_ACCOUNT}",
        "DBT_PROJECT_DIR": "./dbt_project"
      }
    }
  }
}
```

### 5. Run Your First Agent

```bash
# From Cursor's terminal or directly:
python agents/quality_scanner.py --target dev

# Or invoke via Cursor chat:
# "Scan my marts layer for data quality issues and generate tests"
```

---

## Project Structure

```
dbt-agentic-quality/
├── .cursor/                    # Cursor IDE configuration
│   ├── mcp.json                # MCP server connection config
│   └── rules.md                # Cursor rules for agentic behavior
├── .github/workflows/          # CI/CD pipelines
│   ├── ci.yml                  # PR checks: lint + test
│   └── data_quality_scan.yml   # Scheduled quality scans
├── agents/                     # Python agent implementations
│   ├── __init__.py
│   ├── base_agent.py           # Abstract agent with MCP client
│   ├── quality_scanner.py      # Scans models for quality issues
│   ├── test_writer.py          # Auto-generates dbt tests
│   ├── anomaly_detector.py     # Statistical anomaly detection
│   └── remediation_agent.py    # Suggests/applies fixes
├── mcp_server/                 # MCP tool server (Node.js)
│   ├── package.json
│   ├── server.js               # Main MCP server entry point
│   ├── tools/                  # Tool implementations
│   │   ├── dbt_tools.js        # dbt run/test/compile/docs
│   │   ├── snowflake_tools.js  # Query, inspect, profile
│   │   └── quality_tools.js    # Custom quality-check tools
│   └── prompts/                # MCP prompt templates
│       └── quality_prompts.js
├── dbt_project/                # dbt project root
│   ├── dbt_project.yml
│   ├── packages.yml
│   ├── models/
│   │   ├── staging/            # Raw source cleaning
│   │   ├── intermediate/       # Business logic joins
│   │   ├── marts/              # Analytics-ready tables
│   │   └── data_quality/       # Quality metric models
│   ├── macros/                 # Reusable SQL + Jinja
│   ├── tests/generic/          # Custom generic tests
│   ├── seeds/                  # Static reference data
│   └── analyses/               # Ad-hoc quality queries
├── omni/                       # Omni BI configuration
│   ├── dashboards/
│   │   └── data_quality.yml    # Quality dashboard spec
│   └── explores/
│       └── quality_metrics.yml # Explore definitions
├── scripts/                    # Setup and utility scripts
│   ├── bootstrap_snowflake.py
│   └── run_full_scan.sh
├── config/                     # Configuration templates
│   ├── profiles.example.yml
│   └── agent_config.yml        # Agent behavior settings
├── docs/architecture/          # Architecture documentation
│   └── adr-001-mcp-design.md
├── requirements.txt
├── pyproject.toml
└── LICENSE
```

---

## Agents

### Quality Scanner

Connects to Snowflake via MCP, profiles every model in a target layer, and surfaces issues:

| Check                  | Description                                    |
|------------------------|------------------------------------------------|
| Null-rate spikes       | Columns with null % above threshold            |
| Cardinality drift      | Unexpected unique-value changes                |
| Freshness violations   | Source tables not updated within SLA            |
| Schema drift           | New/dropped/renamed columns since last run     |
| Distribution anomalies | Statistical outliers in numeric columns         |
| Referential integrity  | Foreign-key violations across models            |

```bash
python agents/quality_scanner.py \
  --target dev \
  --layer marts \
  --threshold 0.05
```

### Test Writer

Takes scanner output and generates dbt YAML tests + custom SQL tests:

```bash
python agents/test_writer.py \
  --scan-results ./output/scan_2025-05-15.json \
  --auto-apply
```

### Anomaly Detector

Runs on a schedule (via GitHub Actions or cron) to detect statistical anomalies:

```bash
python agents/anomaly_detector.py \
  --lookback-days 30 \
  --sensitivity medium
```

### Remediation Agent

Suggests SQL fixes, schema patches, or dbt config changes — and optionally applies them:

```bash
python agents/remediation_agent.py \
  --issues ./output/anomalies_2025-05-15.json \
  --mode suggest   # or --mode apply
```

---

## MCP Tools Reference

The MCP server exposes these tool families to Cursor and the agents:

### dbt Tools

| Tool                 | Description                               |
|----------------------|-------------------------------------------|
| `dbt_run`            | Execute `dbt run` with optional selectors |
| `dbt_test`           | Execute `dbt test` with result parsing    |
| `dbt_compile`        | Compile SQL for a model                   |
| `dbt_ls`             | List models/sources/tests                 |
| `dbt_generate_docs`  | Build and serve dbt docs                  |
| `dbt_parse_manifest` | Read manifest.json for metadata           |

### Snowflake Tools

| Tool                    | Description                            |
|-------------------------|----------------------------------------|
| `sf_query`              | Execute arbitrary SQL (read-only)      |
| `sf_profile_table`      | Column stats, nulls, cardinality       |
| `sf_schema_inspect`     | List tables/views/columns in a schema  |
| `sf_freshness_check`    | Compare max timestamp to SLA           |
| `sf_row_count_history`  | Row counts over time for drift         |

### Quality Tools

| Tool                    | Description                            |
|-------------------------|----------------------------------------|
| `qa_null_scan`          | Scan for null-rate anomalies           |
| `qa_distribution_check` | Statistical distribution profiling     |
| `qa_referential_check`  | FK/PK integrity validation             |
| `qa_generate_test`      | Write a dbt test YAML block            |
| `qa_score_model`        | Composite quality score (0-100)        |

---

## Omni Integration

Quality metrics land in Snowflake's `DATA_QUALITY` schema, which Omni reads to power:

- **Data Quality Scorecard** — model-level quality scores over time
- **Freshness Tracker** — SLA compliance heatmap
- **Anomaly Feed** — chronological list of detected anomalies with severity
- **Test Coverage** — % of columns with at least one test, by layer

See `omni/dashboards/data_quality.yml` for the dashboard definition.

---

## Cursor Integration

The `.cursor/rules.md` file configures Cursor's AI to understand this project's conventions. When you open the project in Cursor and chat with the AI, it can:

1. **"Scan the orders mart for quality issues"** → invokes the Quality Scanner agent via MCP
2. **"Write tests for any columns with >5% nulls"** → runs Test Writer
3. **"Show me the freshness SLA status"** → queries Snowflake via MCP, returns a table
4. **"Why did `fct_orders.total_amount` spike yesterday?"** → runs Anomaly Detector on that column
5. **"Fix the schema drift in `stg_payments`"** → Remediation Agent suggests a migration

---

## CI/CD

### PR Checks (`.github/workflows/ci.yml`)

Every pull request runs:
- `dbt build --select state:modified+` (changed models + downstream)
- `sqlfluff lint` on modified SQL
- Agent-generated test validation

### Scheduled Scans (`.github/workflows/data_quality_scan.yml`)

Runs nightly:
- Full quality scan across all marts
- Anomaly detection with 30-day lookback
- Results posted to a Snowflake audit table + Slack notification

---

## Configuration

### `config/agent_config.yml`

```yaml
quality_scanner:
  null_threshold: 0.05          # Flag columns with > 5% nulls
  freshness_sla_hours: 24       # Max hours since last load
  cardinality_drift_pct: 0.10   # Flag > 10% cardinality change
  layers:
    - staging
    - intermediate
    - marts

anomaly_detector:
  lookback_days: 30
  sensitivity: medium            # low | medium | high
  methods:
    - z_score
    - iqr
    - isolation_forest

test_writer:
  auto_apply: false              # Set true to auto-commit tests
  test_types:
    - not_null
    - unique
    - accepted_values
    - relationships
    - custom_sql

remediation:
  mode: suggest                  # suggest | apply
  require_approval: true
  max_auto_fixes_per_run: 5
```

---

## Contributing

1. Fork the repo
2. Create a feature branch (`git checkout -b feat/my-feature`)
3. Run tests (`dbt test && pytest agents/`)
4. Open a PR

---

## License

MIT — see [LICENSE](LICENSE) for details.
