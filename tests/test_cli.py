# Ref: docs/adr/0001-arquitectura-orquestador-lotes-mas-cli-determinista.md
"""Unit tests for project_manager.cli."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from project_manager.audit_ingestor import AuditIngestError
from project_manager.batch_creator import BatchCreateError
from project_manager.cli import main
from project_manager.models import (
    AuditIngestItem,
    AuditIngestReport,
    BatchCreateItem,
    BatchCreateReport,
    BatchInspectionBundle,
    BatchSummaryItem,
    BatchSummaryReport,
    CeremonyLevel,
    GateCheckResult,
    GateStage,
    GitWorkspaceStatus,
    LandResult,
    MilestoneInfo,
    ModelProfile,
)


class TestCLI(unittest.TestCase):
    """Tests for `pm-agent` CLI subcommands (`inspect`, `gate`, `batch-summary`)."""

    @patch("project_manager.cli.inspect_batch")
    def test_cli_inspect_to_file(self, mock_inspect: unittest.mock.MagicMock) -> None:
        mock_inspect.return_value = BatchInspectionBundle(
            repo="JerbilX/Project-Manager-Agent",
            local_path="/tmp/repo",
            git_status=GitWorkspaceStatus(branch="dev", is_clean=True, synced_with_origin_dev=True),
            milestones=[
                MilestoneInfo(
                    number=1,
                    title="v0.1.0",
                    description="Base",
                    open_issues=2,
                    closed_issues=3,
                )
            ],
            roadmap_path="docs/ROADMAP.md",
            roadmap_headings=["Roadmap", "Hito 1"],
        )
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "inspect.json"
            code = main(["inspect", "/tmp/repo", "--issues", "1,2", "--no-fetch", "--compact", "--out", str(out_file)])
            self.assertEqual(code, 0)
            mock_inspect.assert_called_once_with(
                "/tmp/repo",
                issue_numbers=[1, 2],
                label=None,
                limit=30,
                fetch=False,
                compact=True,
            )
            payload = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertEqual(payload["repo"], "JerbilX/Project-Manager-Agent")
            self.assertEqual(payload["roadmap_path"], "docs/ROADMAP.md")
            self.assertEqual(payload["roadmap_headings"], ["Roadmap", "Hito 1"])
            self.assertEqual(
                payload["milestones"],
                [
                    {
                        "number": 1,
                        "title": "v0.1.0",
                        "description": "Base",
                        "open_issues": 2,
                        "closed_issues": 3,
                    }
                ],
            )

    @patch("project_manager.cli.run_pre_task_gate")
    def test_cli_gate_pre_task_exit_codes(self, mock_gate: unittest.mock.MagicMock) -> None:
        mock_gate.return_value = GateCheckResult(
            repo="JerbilX/Repo",
            stage=GateStage.PRE_TASK,
            passed=True,
            checks={"on_dev_branch": True},
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["gate", "/tmp/repo", "--stage", "pre-task", "--no-fetch"])
        self.assertEqual(code, 0)

        mock_gate.return_value = GateCheckResult(
            repo="JerbilX/Repo",
            stage=GateStage.PRE_TASK,
            passed=False,
            checks={"on_dev_branch": False},
            errors=["Not on dev"],
        )
        buf_fail = io.StringIO()
        with redirect_stdout(buf_fail):
            code_fail = main(["gate", "/tmp/repo", "--stage", "pre-task", "--no-fetch"])
        self.assertEqual(code_fail, 1)

    @patch("project_manager.cli.run_post_merge_gate")
    def test_cli_gate_post_merge_validation(self, mock_post: unittest.mock.MagicMock) -> None:
        err_buf = io.StringIO()
        with redirect_stderr(err_buf):
            code_missing = main(["gate", "/tmp/repo", "--stage", "post-merge"])
        self.assertEqual(code_missing, 1)
        self.assertIn("requires both --issue", err_buf.getvalue())

        mock_post.return_value = GateCheckResult(
            repo="JerbilX/Repo",
            stage=GateStage.POST_MERGE,
            passed=True,
            checks={"issue_closed": True, "pr_merged_to_dev": True},
        )
        out_buf = io.StringIO()
        with redirect_stdout(out_buf):
            code_ok = main(
                ["gate", "/tmp/repo", "--stage", "post-merge", "--issue", "1", "--pr", "2", "--no-fetch"]
            )
        self.assertEqual(code_ok, 0)

    @patch("project_manager.cli.build_batch_summary")
    def test_cli_batch_summary_markdown(self, mock_summary: unittest.mock.MagicMock) -> None:
        mock_summary.return_value = BatchSummaryReport(
            repo="JerbilX/Repo",
            local_path="/tmp/repo",
            git_status=None,
            all_completed=True,
            ready_for_release_eval=True,
            items=[
                BatchSummaryItem(
                    issue_number=1,
                    issue_title="Init",
                    issue_state="CLOSED",
                    issue_url="u1",
                    pr_number=2,
                    pr_state="MERGED",
                    pr_url="u2",
                    completed=True,
                )
            ],
            markdown_summary="## Batch Execution Summary — `JerbilX/Repo`",
        )
        out_buf = io.StringIO()
        with redirect_stdout(out_buf):
            code = main(
                ["batch-summary", "/tmp/repo", "--issues", "1", "--format", "markdown", "--no-fetch"]
            )
        self.assertEqual(code, 0)
        self.assertIn("Batch Execution Summary", out_buf.getvalue())

    @patch("project_manager.cli.ingest_audit_report")
    def test_cli_ingest_audit_dry_run_confirm_and_error(
        self,
        mock_ingest: unittest.mock.MagicMock,
    ) -> None:
        mock_ingest.return_value = AuditIngestReport(
            repo="JerbilX/Repo",
            report_path="/tmp/audit_report.json",
            min_priority="HIGH",
            dry_run=True,
            summary="1 high finding",
            total_findings=1,
            selected_count=1,
            skipped_count=0,
            items=[
                AuditIngestItem(
                    finding_id="AUD-001",
                    priority="HIGH",
                    title="refactor(core): fix drift",
                    body="body",
                    suggested_ceremony=CeremonyLevel.N2,
                    model_profile=ModelProfile.BALANCED,
                    recommended_model="Gemini 4 Carbon Medium",
                    status="dry-run",
                )
            ],
        )
        out_buf = io.StringIO()
        with redirect_stdout(out_buf):
            code = main(["ingest-audit", "JerbilX/Repo", "--report", "/tmp/audit_report.json"])
        self.assertEqual(code, 0)
        mock_ingest.assert_called_once_with(
            "JerbilX/Repo",
            report_path="/tmp/audit_report.json",
            min_priority="HIGH",
            confirm=False,
        )
        payload = json.loads(out_buf.getvalue())
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["items"][0]["finding_id"], "AUD-001")
        self.assertEqual(payload["items"][0]["model_profile"], "balanced")
        self.assertEqual(payload["items"][0]["recommended_model"], "Gemini 4 Carbon Medium")

        mock_ingest.side_effect = AuditIngestError("Invalid audit report")
        err_buf = io.StringIO()
        with redirect_stderr(err_buf):
            err_code = main(
                [
                    "ingest-audit",
                    "JerbilX/Repo",
                    "--report",
                    "/tmp/bad.json",
                    "--min-priority",
                    "medium",
                    "--confirm",
                ]
            )
        self.assertEqual(err_code, 1)
        self.assertIn("Invalid audit report", err_buf.getvalue())

    @patch("project_manager.cli.land_pr")
    def test_cli_land_exit_codes_and_json(self, mock_land: unittest.mock.MagicMock) -> None:
        mock_land.return_value = LandResult(
            repo="JerbilX/Repo",
            local_path="/tmp/repo",
            issue_number=17,
            pr_number=25,
            passed=True,
            steps={"pr_merged": True, "post_merge_verified": True},
            deleted_local_branch="feat/issue-17-land",
        )
        out_buf = io.StringIO()
        with redirect_stdout(out_buf):
            code = main(["land", "/tmp/repo", "--issue", "17", "--pr", "25", "--no-fetch", "--wait", "--wait-timeout", "45"])
        self.assertEqual(code, 0)
        mock_land.assert_called_once_with(
            "/tmp/repo",
            issue_number=17,
            pr_number=25,
            fetch=False,
            wait=True,
            wait_timeout=45,
        )
        payload = json.loads(out_buf.getvalue())
        self.assertTrue(payload["passed"])
        self.assertEqual(payload["deleted_local_branch"], "feat/issue-17-land")

        mock_land.return_value = LandResult(
            repo="JerbilX/Repo",
            local_path="/tmp/repo",
            issue_number=17,
            pr_number=25,
            passed=False,
            steps={"pr_merged": False},
            errors=["Step 'pr_merged' failed"],
        )
        fail_buf = io.StringIO()
        with redirect_stdout(fail_buf):
            fail_code = main(["land", "/tmp/repo", "--issue", "17", "--pr", "25"])
        self.assertEqual(fail_code, 1)
        fail_payload = json.loads(fail_buf.getvalue())
        self.assertFalse(fail_payload["passed"])

    @patch("project_manager.cli.create_batch_from_spec")
    def test_cli_create_batch_dry_run_confirm_and_error(
        self,
        mock_create_batch: unittest.mock.MagicMock,
    ) -> None:
        mock_create_batch.return_value = BatchCreateReport(
            repo="JerbilX/Repo",
            spec_path="/tmp/batch_spec.json",
            dry_run=True,
            epic="Epic X",
            total_issues=1,
            topological_order=["T1"],
            items=[
                BatchCreateItem(
                    key="T1",
                    title="feat(epic): base",
                    ceremony=CeremonyLevel.N2,
                    body="body",
                    rendered_body="rendered",
                    milestone="v0.2.0",
                )
            ],
        )
        out_buf = io.StringIO()
        with redirect_stdout(out_buf):
            code = main(["create-batch", "JerbilX/Repo", "--spec", "/tmp/batch_spec.json"])
        self.assertEqual(code, 0)
        mock_create_batch.assert_called_once_with(
            "JerbilX/Repo",
            spec_path="/tmp/batch_spec.json",
            confirm=False,
        )
        payload = json.loads(out_buf.getvalue())
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["topological_order"], ["T1"])
        self.assertEqual(payload["items"][0]["milestone"], "v0.2.0")

        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "created.json"
            code_confirm = main(
                [
                    "create-batch",
                    "JerbilX/Repo",
                    "--spec",
                    "/tmp/batch_spec.json",
                    "--confirm",
                    "--out",
                    str(out_file),
                ]
            )
            self.assertEqual(code_confirm, 0)
            self.assertTrue(out_file.is_file())
        self.assertEqual(mock_create_batch.call_args.kwargs["confirm"], True)

        mock_create_batch.side_effect = BatchCreateError("Dependency cycle detected")
        err_buf = io.StringIO()
        with redirect_stderr(err_buf):
            err_code = main(["create-batch", "JerbilX/Repo", "--spec", "/tmp/bad_spec.json", "--dry-run"])
        self.assertEqual(err_code, 1)
        self.assertIn("Dependency cycle detected", err_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
