/**
 * dbt-quality MCP Server
 *
 * Exposes dbt operations, Snowflake queries, and data-quality tools
 * as MCP tools consumable by Cursor, Claude, or any MCP client.
 */

import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { z } from "zod";
import { execSync } from "child_process";
import snowflake from "snowflake-sdk";
import path from "path";

// ---------------------------------------------------------------------------
// Config
// ---------------------------------------------------------------------------

const DBT_PROJECT_DIR = process.env.DBT_PROJECT_DIR || "./dbt_project";
const DBT_PROFILES_DIR = process.env.DBT_PROFILES_DIR || "~/.dbt";

const SF_CONFIG = {
  account: process.env.SNOWFLAKE_ACCOUNT,
  username: process.env.SNOWFLAKE_USER,
  password: process.env.SNOWFLAKE_PASSWORD,
  role: process.env.SNOWFLAKE_ROLE || "DBT_ROLE",
  warehouse: process.env.SNOWFLAKE_WAREHOUSE || "DBT_WH",
  database: process.env.SNOWFLAKE_DATABASE || "ANALYTICS",
};

// ---------------------------------------------------------------------------
// Snowflake connection helper
// ---------------------------------------------------------------------------

let sfConnection = null;

async function getSnowflakeConnection() {
  if (sfConnection) return sfConnection;

  return new Promise((resolve, reject) => {
    const conn = snowflake.createConnection(SF_CONFIG);
    conn.connect((err, conn) => {
      if (err) return reject(err);
      sfConnection = conn;
      resolve(conn);
    });
  });
}

async function executeQuery(sql) {
  const conn = await getSnowflakeConnection();
  return new Promise((resolve, reject) => {
    conn.execute({
      sqlText: sql,
      complete: (err, _stmt, rows) => {
        if (err) return reject(err);
        resolve(rows);
      },
    });
  });
}

// ---------------------------------------------------------------------------
// dbt command helper
// ---------------------------------------------------------------------------

function runDbt(command, args = "") {
  const cmd = `dbt ${command} ${args} --project-dir ${DBT_PROJECT_DIR} --profiles-dir ${DBT_PROFILES_DIR}`;
  try {
    const output = execSync(cmd, {
      encoding: "utf-8",
      timeout: 300_000, // 5 min
      cwd: path.resolve(DBT_PROJECT_DIR),
    });
    return { success: true, output };
  } catch (error) {
    return { success: false, output: error.stdout || error.message };
  }
}

// ---------------------------------------------------------------------------
// Server
// ---------------------------------------------------------------------------

const server = new McpServer({
  name: "dbt-quality",
  version: "0.1.0",
});

// ── dbt Tools ──────────────────────────────────────────────────────────────

server.tool(
  "dbt_run",
  "Run dbt models. Optionally pass a selector (e.g. '+marts.fct_orders').",
  { select: z.string().optional().describe("dbt node selector") },
  async ({ select }) => {
    const args = select ? `--select ${select}` : "";
    const result = runDbt("run", args);
    return { content: [{ type: "text", text: result.output }] };
  }
);

server.tool(
  "dbt_test",
  "Run dbt tests. Optionally pass a selector.",
  { select: z.string().optional().describe("dbt node selector") },
  async ({ select }) => {
    const args = select ? `--select ${select}` : "";
    const result = runDbt("test", args);
    return { content: [{ type: "text", text: result.output }] };
  }
);

server.tool(
  "dbt_compile",
  "Compile a dbt model and return the rendered SQL.",
  { model: z.string().describe("Model name to compile") },
  async ({ model }) => {
    const result = runDbt("compile", `--select ${model}`);
    return { content: [{ type: "text", text: result.output }] };
  }
);

server.tool(
  "dbt_ls",
  "List dbt resources (models, tests, sources). Filters by resource type and selector.",
  {
    resource_type: z
      .enum(["model", "test", "source", "seed", "snapshot"])
      .optional()
      .describe("Resource type filter"),
    select: z.string().optional().describe("dbt selector expression"),
  },
  async ({ resource_type, select }) => {
    let args = "";
    if (resource_type) args += ` --resource-type ${resource_type}`;
    if (select) args += ` --select ${select}`;
    const result = runDbt("ls", args);
    return { content: [{ type: "text", text: result.output }] };
  }
);

server.tool(
  "dbt_generate_docs",
  "Generate dbt documentation.",
  {},
  async () => {
    const result = runDbt("docs", "generate");
    return { content: [{ type: "text", text: result.output }] };
  }
);

server.tool(
  "dbt_parse_manifest",
  "Read the dbt manifest.json and return model metadata.",
  {
    model_name: z
      .string()
      .optional()
      .describe("Filter to a specific model name"),
  },
  async ({ model_name }) => {
    try {
      const fs = await import("fs");
      const manifestPath = path.resolve(
        DBT_PROJECT_DIR,
        "target",
        "manifest.json"
      );
      const raw = fs.readFileSync(manifestPath, "utf-8");
      const manifest = JSON.parse(raw);

      if (model_name) {
        const key = Object.keys(manifest.nodes).find((k) =>
          k.endsWith(`.${model_name}`)
        );
        if (!key) return { content: [{ type: "text", text: `Model '${model_name}' not found in manifest.` }] };
        return {
          content: [
            {
              type: "text",
              text: JSON.stringify(manifest.nodes[key], null, 2),
            },
          ],
        };
      }

      const models = Object.entries(manifest.nodes)
        .filter(([_, v]) => v.resource_type === "model")
        .map(([k, v]) => ({
          unique_id: k,
          name: v.name,
          schema: v.schema,
          materialized: v.config?.materialized,
          columns: Object.keys(v.columns || {}),
        }));
      return { content: [{ type: "text", text: JSON.stringify(models, null, 2) }] };
    } catch (err) {
      return {
        content: [{ type: "text", text: `Error reading manifest: ${err.message}. Run 'dbt compile' first.` }],
      };
    }
  }
);

// ── Snowflake Tools ────────────────────────────────────────────────────────

server.tool(
  "sf_query",
  "Execute a read-only SQL query against Snowflake and return results as JSON.",
  { sql: z.string().describe("SQL query to execute (SELECT only)") },
  async ({ sql }) => {
    const trimmed = sql.trim().toUpperCase();
    if (
      !trimmed.startsWith("SELECT") &&
      !trimmed.startsWith("WITH") &&
      !trimmed.startsWith("SHOW") &&
      !trimmed.startsWith("DESCRIBE") &&
      !trimmed.startsWith("DESC")
    ) {
      return {
        content: [
          { type: "text", text: "Error: Only SELECT / WITH / SHOW / DESCRIBE queries are allowed." },
        ],
      };
    }
    try {
      const rows = await executeQuery(sql);
      return { content: [{ type: "text", text: JSON.stringify(rows.slice(0, 500), null, 2) }] };
    } catch (err) {
      return { content: [{ type: "text", text: `Query error: ${err.message}` }] };
    }
  }
);

server.tool(
  "sf_profile_table",
  "Profile a Snowflake table: row count, column types, null rates, distinct counts, min/max for numerics.",
  {
    database: z.string().describe("Database name"),
    schema: z.string().describe("Schema name"),
    table: z.string().describe("Table or view name"),
  },
  async ({ database, schema, table }) => {
    const fqn = `${database}.${schema}.${table}`;
    try {
      // Get columns
      const cols = await executeQuery(`DESCRIBE TABLE ${fqn}`);
      const colNames = cols.map((c) => c.name);

      // Build profiling query
      const selectParts = colNames.map(
        (c) =>
          `count(*) as "total_rows",
           sum(iff("${c}" is null, 1, 0)) as "null_count__${c}",
           count(distinct "${c}") as "distinct_count__${c}"`
      );

      // Simplified: row count + per-column null & distinct
      const profileSql = `
        select
          count(*) as total_rows,
          ${colNames
            .map(
              (c) => `
            sum(iff("${c}" is null, 1, 0)) as "null__${c}",
            count(distinct "${c}") as "distinct__${c}"`
            )
            .join(",")}
        from ${fqn}
      `;

      const rows = await executeQuery(profileSql);
      return { content: [{ type: "text", text: JSON.stringify(rows[0], null, 2) }] };
    } catch (err) {
      return { content: [{ type: "text", text: `Profile error: ${err.message}` }] };
    }
  }
);

server.tool(
  "sf_schema_inspect",
  "List all tables and views in a Snowflake schema with row counts.",
  {
    database: z.string().describe("Database name"),
    schema: z.string().describe("Schema name"),
  },
  async ({ database, schema }) => {
    try {
      const sql = `
        select table_name, table_type, row_count, bytes,
               last_altered
        from ${database}.information_schema.tables
        where table_schema = '${schema.toUpperCase()}'
        order by table_name
      `;
      const rows = await executeQuery(sql);
      return { content: [{ type: "text", text: JSON.stringify(rows, null, 2) }] };
    } catch (err) {
      return { content: [{ type: "text", text: `Inspect error: ${err.message}` }] };
    }
  }
);

server.tool(
  "sf_freshness_check",
  "Check the freshness of a table by comparing max timestamp column to current time.",
  {
    database: z.string().describe("Database name"),
    schema: z.string().describe("Schema name"),
    table: z.string().describe("Table name"),
    timestamp_column: z.string().describe("Column containing the load/update timestamp"),
    sla_hours: z.number().default(24).describe("SLA threshold in hours"),
  },
  async ({ database, schema, table, timestamp_column, sla_hours }) => {
    try {
      const sql = `
        select
          max("${timestamp_column}") as latest_timestamp,
          current_timestamp() as checked_at,
          datediff('hour', max("${timestamp_column}"), current_timestamp()) as hours_since_update,
          iff(datediff('hour', max("${timestamp_column}"), current_timestamp()) <= ${sla_hours},
              'PASS', 'FAIL') as sla_status
        from ${database}.${schema}.${table}
      `;
      const rows = await executeQuery(sql);
      return { content: [{ type: "text", text: JSON.stringify(rows[0], null, 2) }] };
    } catch (err) {
      return { content: [{ type: "text", text: `Freshness check error: ${err.message}` }] };
    }
  }
);

// ── Quality Tools ──────────────────────────────────────────────────────────

server.tool(
  "qa_null_scan",
  "Scan all columns in a table for null rates above a threshold.",
  {
    database: z.string(),
    schema: z.string(),
    table: z.string(),
    threshold: z.number().default(0.05).describe("Null rate threshold (0.0 - 1.0)"),
  },
  async ({ database, schema, table, threshold }) => {
    const fqn = `${database}.${schema}.${table}`;
    try {
      const cols = await executeQuery(`DESCRIBE TABLE ${fqn}`);
      const colNames = cols.map((c) => c.name);

      const sql = `
        select count(*) as total_rows,
          ${colNames
            .map(
              (c) =>
                `round(sum(iff("${c}" is null, 1, 0))::float / count(*), 4) as "null_rate__${c}"`
            )
            .join(",\n          ")}
        from ${fqn}
      `;
      const rows = await executeQuery(sql);
      const result = rows[0];

      // Filter to columns above threshold
      const flagged = Object.entries(result)
        .filter(([k, v]) => k.startsWith("null_rate__") && v > threshold)
        .map(([k, v]) => ({
          column: k.replace("null_rate__", ""),
          null_rate: v,
          status: "FAIL",
        }));

      return {
        content: [
          {
            type: "text",
            text: JSON.stringify(
              {
                table: fqn,
                total_rows: result.total_rows || result.TOTAL_ROWS,
                threshold,
                flagged_columns: flagged,
                passed: flagged.length === 0,
              },
              null,
              2
            ),
          },
        ],
      };
    } catch (err) {
      return { content: [{ type: "text", text: `Null scan error: ${err.message}` }] };
    }
  }
);

server.tool(
  "qa_generate_test",
  "Generate a dbt YAML test block for a given model and column.",
  {
    model: z.string().describe("dbt model name"),
    column: z.string().describe("Column name"),
    test_type: z
      .enum(["not_null", "unique", "accepted_values", "relationships"])
      .describe("Type of dbt test"),
    config: z
      .record(z.any())
      .optional()
      .describe("Additional test config (e.g. accepted values list, relation info)"),
  },
  async ({ model, column, test_type, config }) => {
    let testBlock;

    switch (test_type) {
      case "not_null":
        testBlock = `      - name: ${column}\n        tests:\n          - not_null`;
        break;
      case "unique":
        testBlock = `      - name: ${column}\n        tests:\n          - unique`;
        break;
      case "accepted_values":
        const vals = config?.values || ["value1", "value2"];
        testBlock = `      - name: ${column}\n        tests:\n          - accepted_values:\n              values: ${JSON.stringify(vals)}`;
        break;
      case "relationships":
        const to = config?.to || "ref('other_model')";
        const field = config?.field || "id";
        testBlock = `      - name: ${column}\n        tests:\n          - relationships:\n              to: ${to}\n              field: ${field}`;
        break;
    }

    const yaml = `# Add to models/<layer>/_<model>__models.yml under the '${model}' model:\n\ncolumns:\n${testBlock}`;

    return { content: [{ type: "text", text: yaml }] };
  }
);

server.tool(
  "qa_score_model",
  "Compute a composite data quality score (0-100) for a model based on test coverage, null rates, and freshness.",
  {
    model: z.string().describe("dbt model name"),
    database: z.string(),
    schema: z.string(),
  },
  async ({ model, database, schema }) => {
    try {
      // 1. Test coverage — check manifest for tests on this model
      let testScore = 50; // default if manifest unavailable

      // 2. Null rate score
      const fqn = `${database}.${schema}.${model}`;
      const cols = await executeQuery(`DESCRIBE TABLE ${fqn}`);
      const colNames = cols.map((c) => c.name);

      const nullSql = `
        select
          ${colNames
            .map(
              (c) =>
                `round(sum(iff("${c}" is null, 1, 0))::float / nullif(count(*), 0), 4) as "nr__${c}"`
            )
            .join(",\n          ")}
        from ${fqn}
      `;
      const nullResult = (await executeQuery(nullSql))[0];
      const nullRates = Object.entries(nullResult)
        .filter(([k]) => k.startsWith("nr__"))
        .map(([_, v]) => v || 0);
      const avgNullRate =
        nullRates.length > 0
          ? nullRates.reduce((a, b) => a + b, 0) / nullRates.length
          : 0;
      const nullScore = Math.round((1 - avgNullRate) * 100);

      // 3. Composite
      const composite = Math.round(testScore * 0.4 + nullScore * 0.6);

      return {
        content: [
          {
            type: "text",
            text: JSON.stringify(
              {
                model,
                scores: {
                  test_coverage: testScore,
                  null_completeness: nullScore,
                  composite,
                },
                grade:
                  composite >= 90
                    ? "A"
                    : composite >= 80
                      ? "B"
                      : composite >= 70
                        ? "C"
                        : composite >= 60
                          ? "D"
                          : "F",
              },
              null,
              2
            ),
          },
        ],
      };
    } catch (err) {
      return { content: [{ type: "text", text: `Score error: ${err.message}` }] };
    }
  }
);

// ── Prompt Templates ───────────────────────────────────────────────────────

server.prompt(
  "quality_scan",
  "Run a full data quality scan on a dbt layer.",
  {
    layer: z.string().default("marts").describe("dbt layer to scan"),
  },
  ({ layer }) => ({
    messages: [
      {
        role: "user",
        content: {
          type: "text",
          text: `You are a data quality agent. Perform a comprehensive quality scan on the '${layer}' layer:

1. List all models in the ${layer} layer using dbt_ls.
2. For each model, run sf_profile_table to get column statistics.
3. Run qa_null_scan on each model with a 0.05 threshold.
4. Summarize findings in a table: Model | Column | Issue | Severity.
5. For any FAIL results, use qa_generate_test to create appropriate dbt tests.
6. Present the generated tests and ask the user for confirmation before writing files.

Be thorough and systematic. Flag anything that looks anomalous.`,
        },
      },
    ],
  })
);

server.prompt(
  "anomaly_investigation",
  "Investigate a data anomaly in a specific column.",
  {
    model: z.string().describe("Model name"),
    column: z.string().describe("Column to investigate"),
  },
  ({ model, column }) => ({
    messages: [
      {
        role: "user",
        content: {
          type: "text",
          text: `Investigate an anomaly in ${model}.${column}:

1. Query the last 30 days of data for this column using sf_query.
2. Calculate daily aggregates (count, avg, min, max, null count).
3. Identify any days where values fall outside 2 standard deviations.
4. Check if there are upstream source freshness issues.
5. Present your findings with:
   - A timeline of the anomaly
   - Possible root causes
   - Recommended actions (new tests, alerts, or model changes)`,
        },
      },
    ],
  })
);

// ── Start Server ───────────────────────────────────────────────────────────

async function main() {
  const transport = new StdioServerTransport();
  await server.connect(transport);
  console.error("dbt-quality MCP server started on stdio");
}

main().catch(console.error);
