"""
Remediation Agent

Takes quality issues or anomalies and uses Claude to suggest
(or apply) fixes: dbt tests, SQL patches, config changes.
Groups anomalies by model to reduce API calls.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from datetime import datetime
from pathlib import Path

import click
from rich.console import Console
from rich.panel import Panel
from rich.syntax import Syntax

from agents.base_agent import BaseAgent

console = Console()

# Max issues to send to Claude per model (to control cost/context size)
MAX_ISSUES_PER_MODEL = 10


class RemediationAgent(BaseAgent):
    """
    Suggests and optionally applies remediations for data quality issues.

    Modes:
    - suggest (default): Generate fix proposals, no files modified
    - apply: Write fixes after user confirmation
    """

    def __init__(
        self,
        target="dev",
        issues_path=None,
        mode="suggest",
        require_approval=True,
        max_auto_fixes=5,
        dbt_project_dir="./dbt_project",
    ):
        super().__init__(target=target)
        self.issues_path = issues_path
        self.mode = mode
        self.require_approval = require_approval
        self.max_auto_fixes = max_auto_fixes
        self.dbt_project_dir = Path(dbt_project_dir)
        self.fixes_applied = 0

    def _load_issues(self):
        """Load issues from scanner or anomaly detector output."""
        if not self.issues_path:
            output_dir = Path("output")
            if not output_dir.exists():
                return []
            candidates = sorted(
                list(output_dir.glob("scan_*.json"))
                + list(output_dir.glob("anomalies_*.json")),
                reverse=True,
            )
            if not candidates:
                return []
            self.issues_path = str(candidates[0])

        with open(self.issues_path) as f:
            return json.load(f)

    def _detect_input_type(self, data):
        """Detect whether input is from scanner or anomaly detector."""
        if not data:
            return "unknown"
        first = data[0]
        if "anomalies" in first:
            return "anomaly"
        if "issues" in first:
            return "scan"
        return "unknown"

    def _generate_fix_for_model(self, model, issues, input_type):
        """
        Use Claude to generate fixes for all issues on a single model.
        Groups issues together to reduce API calls.
        """
        # Truncate if too many issues
        if len(issues) > MAX_ISSUES_PER_MODEL:
            console.print("  [dim]Truncating to {} most severe issues[/dim]".format(
                MAX_ISSUES_PER_MODEL))
            # Sort by severity (high first)
            issues = sorted(
                issues,
                key=lambda x: 0 if x.get("severity") == "high" else 1
            )[:MAX_ISSUES_PER_MODEL]

        if input_type == "anomaly":
            prompt = """You are a dbt/Snowflake data quality expert. Analyze these anomalies
detected in the dbt model '{model}' and suggest remediations.

Anomalies:
{issues}

For each distinct problem, suggest a fix. Respond ONLY with a JSON array where each element has:
{{
  "fix_type": "schema_test" | "sql_patch" | "dbt_config" | "model_refactor",
  "description": "What the fix does and why",
  "column": "affected column name",
  "risk_level": "low" | "medium" | "high",
  "file_path": "relative path in dbt project (e.g. models/marts/core/_core_models.yml)",
  "code": "The actual YAML test block, SQL, or config to add",
  "rollback": "How to undo"
}}

Group related anomalies into single fixes where possible (e.g. if multiple columns
spike on the same date, that's one root cause). Use Snowflake SQL dialect.
Suggest dbt_expectations or dbt_utils tests where appropriate.
Respond with ONLY the JSON array, no markdown fences or explanation.""".format(
                model=model,
                issues=json.dumps(issues, indent=2, default=str),
            )
        else:
            prompt = """You are a dbt/Snowflake data quality expert. These issues were found
in the dbt model '{model}':

Issues:
{issues}

For each issue, suggest a fix. Respond ONLY with a JSON array where each element has:
{{
  "fix_type": "schema_test" | "sql_patch" | "dbt_config" | "model_refactor",
  "description": "What the fix does and why",
  "column": "affected column name",
  "risk_level": "low" | "medium" | "high",
  "file_path": "relative path in dbt project",
  "code": "The actual fix code",
  "rollback": "How to undo"
}}

Use Snowflake SQL dialect. Respond with ONLY the JSON array.""".format(
                model=model,
                issues=json.dumps(issues, indent=2, default=str),
            )

        response = self.reason(prompt)

        # Parse JSON response
        try:
            json_str = response
            if "```json" in json_str:
                json_str = json_str.split("```json")[1].split("```")[0]
            elif "```" in json_str:
                json_str = json_str.split("```")[1].split("```")[0]
            fixes = json.loads(json_str.strip())
            if isinstance(fixes, dict):
                fixes = [fixes]
            return fixes
        except (json.JSONDecodeError, IndexError):
            # Fallback: return the raw response as a single manual-review fix
            return [{
                "fix_type": "manual_review",
                "description": response[:800],
                "column": "multiple",
                "risk_level": "medium",
                "file_path": "",
                "code": "",
                "rollback": "N/A",
            }]

    def _apply_fix(self, fix):
        """Apply a fix by writing files. Returns True if applied."""
        if self.fixes_applied >= self.max_auto_fixes:
            console.print("  [yellow]Max auto-fixes ({}) reached. Skipping.[/yellow]".format(
                self.max_auto_fixes))
            return False

        code = fix.get("code", "")
        filepath = fix.get("file_path", "")

        if not code or not filepath:
            console.print("  [yellow]No code or file path to write[/yellow]")
            return False

        full_path = self.dbt_project_dir / filepath
        full_path.parent.mkdir(parents=True, exist_ok=True)

        # Backup existing file
        if full_path.exists():
            backup = full_path.with_suffix(full_path.suffix + ".bak")
            shutil.copy2(full_path, backup)
            console.print("  [dim]Backup: {}[/dim]".format(backup))

        with open(full_path, "w") as f:
            f.write(code)
        console.print("  [green]Applied:[/green] {}".format(full_path))

        self.fixes_applied += 1
        return True

    async def run(self):
        """Execute the remediation workflow."""
        console.print("\n[bold]Remediation Agent[/bold]")
        console.print("  Mode: {}".format(self.mode))

        # Load issues
        issues_data = self._load_issues()
        if not issues_data:
            console.print("[yellow]No issues found. Run a scanner or detector first.[/yellow]")
            return []

        input_type = self._detect_input_type(issues_data)
        console.print("  Source: {} ({} models)".format(self.issues_path, len(issues_data)))
        console.print("  Input type: {}\n".format(input_type))

        all_fixes = []

        for entry in issues_data:
            model = entry.get("model", "unknown")

            # Skip junk models
            if not model.isidentifier():
                continue

            # Get issues or anomalies
            issues = entry.get("anomalies", entry.get("issues", []))
            if not issues:
                continue

            console.print("\n[bold cyan]Remediating:[/bold cyan] {} ({} {})".format(
                model, len(issues), "anomalies" if input_type == "anomaly" else "issues"))

            # Generate fixes for this model (one Claude call per model)
            console.print("  [dim]Generating fixes with Claude...[/dim]")
            try:
                fixes = await asyncio.to_thread(
                    self._generate_fix_for_model, model, issues, input_type
                )
            except Exception as e:
                console.print("  [red]Error generating fixes: {}[/red]".format(e))
                console.print("  [dim]Check that ANTHROPIC_API_KEY is set in .env[/dim]")
                continue

            for fix in fixes:
                fix["model"] = model
                fix_type = fix.get("fix_type", "unknown")
                description = fix.get("description", "No description")
                risk = fix.get("risk_level", "unknown")
                column = fix.get("column", "")
                file_path = fix.get("file_path", "")

                # Display the fix
                header = "[bold]{}[/bold] — {}".format(fix_type, description)
                details = "Column: {} | Risk: {} | File: {}".format(column, risk, file_path)
                console.print(Panel(
                    "{}\n{}".format(header, details),
                    title="Proposed Fix",
                ))

                code = fix.get("code", "")
                if code:
                    # Detect language for syntax highlighting
                    lang = "yaml" if any(kw in code for kw in ["version:", "tests:", "columns:"]) else "sql"
                    try:
                        console.print(Syntax(code, lang, theme="monokai"))
                    except Exception:
                        console.print(code)

                # Apply if in apply mode
                if self.mode == "apply":
                    if self.require_approval:
                        from rich.prompt import Confirm
                        approved = Confirm.ask("  Apply this fix?")
                        if approved:
                            self._apply_fix(fix)
                            fix["status"] = "applied"
                        else:
                            fix["status"] = "skipped"
                    else:
                        self._apply_fix(fix)
                        fix["status"] = "applied"
                else:
                    fix["status"] = "suggested"

                all_fixes.append(fix)

        # Summary
        applied = sum(1 for f in all_fixes if f.get("status") == "applied")
        suggested = sum(1 for f in all_fixes if f.get("status") == "suggested")
        skipped = sum(1 for f in all_fixes if f.get("status") == "skipped")

        console.print("\n[bold]Remediation complete:[/bold]")
        console.print("  Suggested: {} | Applied: {} | Skipped: {}".format(
            suggested, applied, skipped))

        self.results = all_fixes
        Path("output").mkdir(exist_ok=True)
        timestamp = datetime.utcnow().strftime("%Y-%m-%d_%H%M%S")
        output_path = "output/fixes_{}.json".format(timestamp)
        self.save_results(output_path)

        return all_fixes


@click.command()
@click.option("--target", default="dev", help="dbt target environment")
@click.option("--issues", default=None, help="Path to issues JSON")
@click.option("--mode", default="suggest", type=click.Choice(["suggest", "apply"]))
@click.option("--no-approval", is_flag=True, help="Skip approval prompts")
@click.option("--max-fixes", default=5, type=int, help="Max auto-fixes per run")
def main(target, issues, mode, no_approval, max_fixes):
    """Run the Remediation Agent."""
    agent = RemediationAgent(
        target=target,
        issues_path=issues,
        mode=mode,
        require_approval=not no_approval,
        max_auto_fixes=max_fixes,
    )
    asyncio.run(agent.run())


if __name__ == "__main__":
    main()
