# Ref: docs/adr/0001-arquitectura-orquestador-lotes-mas-cli-determinista.md
"""Unit tests for project_manager.inspector."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_manager.inspector import (
    InspectorError,
    _collect_local_workflow_names,
    classify_issue,
    collect_batch_issues,
    collect_git_workspace_status,
    collect_governance_docs,
    collect_open_milestones,
    collect_roadmap,
    collect_workflow_presence,
    detect_file_collisions,
    extract_markdown_headings,
    inspect_batch,
    parse_ceremony_header,
    parse_github_repo_from_remote,
    parse_issue_list_arg,
    parse_model_header,
    plan_batch_execution,
    resolve_issue_model,
    resolve_repo,
    should_include_adr,
)
from project_manager.models import BatchIssue, CeremonyLevel, MilestoneInfo, ModelProfile


def _proc(stdout: str = "", returncode: int = 0, stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=["cmd"], returncode=returncode, stdout=stdout, stderr=stderr)


def _run_git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )


class TestInspectorHelpers(unittest.TestCase):
    """Tests for URL parsing, issue list parsing, classification, and ADR filtering."""

    def test_parse_github_repo_from_remote(self) -> None:
        self.assertEqual(
            parse_github_repo_from_remote("https://github.com/JerbilX/Project-Manager-Agent.git"),
            "JerbilX/Project-Manager-Agent",
        )
        self.assertEqual(
            parse_github_repo_from_remote("git@github.com:JerbilX/PR-Reviewer-Agent.git"),
            "JerbilX/PR-Reviewer-Agent",
        )
        self.assertIsNone(parse_github_repo_from_remote("https://gitlab.com/foo/bar.git"))

    def test_parse_issue_list_arg(self) -> None:
        self.assertEqual(parse_issue_list_arg("4, 5, #6, 4"), [4, 5, 6])
        self.assertEqual(parse_issue_list_arg(""), [])
        self.assertEqual(parse_issue_list_arg(None), [])
        with self.assertRaises(InspectorError):
            parse_issue_list_arg("4,abc")
        with self.assertRaises(InspectorError):
            parse_issue_list_arg("0")

    def test_classify_issue_n2_and_dependencies(self) -> None:
        title = "feat(core): agregar nuevo módulo de persistencia y ADR"
        body = (
            "Depende de #2 y requires #3.\n"
            "Modificar `src/project_manager/models.py` y `docs/adr/0002-persistencia.md`.\n"
            "### Objetivos Técnicos\n- Implementar motor\n"
            "### Criterios de Aceptación\n- [ ] Tests en verde"
        )
        ceremony, requires_adr, files, deps = classify_issue(4, title, body, ["enhancement"])
        self.assertEqual(ceremony, CeremonyLevel.N2)
        self.assertTrue(requires_adr)
        self.assertIn("src/project_manager/models.py", files)
        self.assertIn("docs/adr/0002-persistencia.md", files)
        self.assertEqual(deps, [2, 3])

    def test_classify_issue_n1_simple_fix(self) -> None:
        title = "fix(cli): corregir typo en mensaje de ayuda de src/project_manager/cli.py"
        body = "Ajuste menor de texto en CLI."
        ceremony, requires_adr, files, deps = classify_issue(7, title, body, ["n1", "bug"])
        self.assertEqual(ceremony, CeremonyLevel.N1)
        self.assertFalse(requires_adr)
        self.assertEqual(files, ["src/project_manager/cli.py"])
        self.assertEqual(deps, [])

    def test_should_include_adr(self) -> None:
        accepted = "---\nstatus: accepted\ndate: 2026-11-22\n---\n# ADR 1"
        rejected = "---\nstatus: rejected\ndate: 2026-11-22\n---\n# ADR 2"
        superseded = "---\nstatus: superseded by ADR-0003\n---\n# ADR 1"
        self.assertTrue(should_include_adr(accepted))
        self.assertFalse(should_include_adr(rejected))
        self.assertFalse(should_include_adr(superseded))
        self.assertTrue(should_include_adr("# Sin frontmatter"))

    def test_parse_model_and_ceremony_headers_and_markdown_variants(self) -> None:
        self.assertEqual(
            parse_model_header("**Ceremony:** N2\n**Model:** balanced (Gemini 4 Carbon Medium)\n"),
            (ModelProfile.BALANCED, "Gemini 4 Carbon Medium"),
        )
        self.assertEqual(
            parse_model_header("**model**: FAST (Flash)"),
            (ModelProfile.FAST, "Flash"),
        )
        self.assertEqual(
            parse_model_header("- **Model:** `balanced` (`Gemini 4 Carbon (Medium)`)"),
            (ModelProfile.BALANCED, "Gemini 4 Carbon (Medium)"),
        )
        self.assertEqual(
            parse_model_header("Model: DEEP"),
            (ModelProfile.DEEP, "Neon High / Pro"),
        )
        self.assertEqual(
            parse_model_header("__Model:__ fast ()"),
            (ModelProfile.FAST, "Gemini Helium Medium"),
        )
        self.assertEqual(
            parse_model_header("*Model:* deep — Neon High / Pro"),
            (ModelProfile.DEEP, "Neon High / Pro"),
        )
        fenced_only = (
            "Texto sin cabecera\n```markdown\n**Ceremony:** N2\n**Model:** deep (Pro)\n```\n"
        )
        self.assertIsNone(parse_model_header(fenced_only))
        self.assertIsNone(parse_ceremony_header(fenced_only))

        ceremony_n1, _, _, _ = classify_issue(
            9,
            "feat(ui): pequeño ajuste visual",
            "**Ceremony:** N1\n**Model:** fast (Flash)\nAjustar padding.",
            [],
        )
        self.assertEqual(ceremony_n1, CeremonyLevel.N1)

        ceremony_n2, _, _, _ = classify_issue(
            10,
            "fix(core): revisar invariantes",
            "- **Ceremony**: `n2`\nDetalle técnico.",
            [],
        )
        self.assertEqual(ceremony_n2, CeremonyLevel.N2)

    def test_resolve_issue_model_fallbacks_and_override(self) -> None:
        self.assertEqual(
            resolve_issue_model("Sin metadato", CeremonyLevel.N1, requires_adr_review=False),
            (ModelProfile.FAST, "Gemini Helium Medium"),
        )
        self.assertEqual(
            resolve_issue_model("Sin metadato", CeremonyLevel.N2, requires_adr_review=False),
            (ModelProfile.FAST, "Gemini Helium Medium"),
        )
        self.assertEqual(
            resolve_issue_model("Sin metadato", CeremonyLevel.N2, requires_adr_review=True),
            (ModelProfile.BALANCED, "Gemini 4 Carbon Medium"),
        )
        # Explicit **Model:** deep still works; heuristic never auto-assigns deep
        self.assertEqual(
            resolve_issue_model(
                "**Model:** deep (Neon High / Pro)\nCambio estructural complejo",
                CeremonyLevel.N2,
                requires_adr_review=True,
            ),
            (ModelProfile.DEEP, "Neon High / Pro"),
        )
        # Explicit **Model:** overrides heuristic ADR fallback (e.g. referencing an existing ADR)
        self.assertEqual(
            resolve_issue_model(
                "**Model:** balanced (Gemini 4 Carbon Medium)\nExtiende docs/adr/0001-ok.md",
                CeremonyLevel.N2,
                requires_adr_review=True,
            ),
            (ModelProfile.BALANCED, "Gemini 4 Carbon Medium"),
        )

    def test_classify_issue_negated_and_preserved_adr_and_legacy_headers(self) -> None:
        # Negated Spanish/English ADR mentions and preserved ADR references should not trigger ADR review
        ceremony_es, adr_es, _, _ = classify_issue(
            11,
            "fix(ui): ajustar layout",
            "Cambio visual sin cambios de esquema ni persistencia. No requiere ADR. "
            "Respetando ADR-0005 y preservando docs/adr/0005-ui.md.",
            [],
        )
        self.assertEqual(ceremony_es, CeremonyLevel.N1)
        self.assertFalse(adr_es)

        ceremony_en, adr_en, _, _ = classify_issue(
            12,
            "feat(inspector): analyze backlog flags",
            "## Nivel Estimado\n`N1`\n\n"
            "Pure analysis without schema changes and without persistence changes, "
            "preserving ADR-0001.",
            [],
        )
        self.assertEqual(ceremony_en, CeremonyLevel.N1)
        self.assertFalse(adr_en)

        ceremony_legacy_n2, adr_legacy_n2, _, _ = classify_issue(
            13,
            "refactor(core): limpiar helpers",
            "## Nivel Estimado\n`N2` — Refactor multiarchivo sin cambios de arquitectura.",
            [],
        )
        self.assertEqual(ceremony_legacy_n2, CeremonyLevel.N2)
        self.assertFalse(adr_legacy_n2)


class TestInspectorCollection(unittest.TestCase):
    """Tests for workspace inspection, governance loading, and batch issue collection."""

    def test_collect_governance_docs_local(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "CONTRIBUTING.md").write_text("Contributing guide", encoding="utf-8")
            rules_dir = root / ".agents" / "rules"
            rules_dir.mkdir(parents=True)
            (rules_dir / "style.md").write_text("Rule 1", encoding="utf-8")
            adr_dir = root / "docs" / "adr"
            adr_dir.mkdir(parents=True)
            (adr_dir / "0001-ok.md").write_text("---\nstatus: accepted\n---\n# Ok", encoding="utf-8")
            (adr_dir / "0002-old.md").write_text("---\nstatus: rejected\n---\n# No", encoding="utf-8")

            docs = collect_governance_docs("JerbilX/Repo", root)
            self.assertIn("CONTRIBUTING.md", docs)
            self.assertIn(".agents/rules/style.md", docs)
            self.assertIn("docs/adr/0001-ok.md", docs)
            self.assertNotIn("docs/adr/0002-old.md", docs)

    @patch("project_manager.inspector.run_cmd")
    def test_collect_git_workspace_status_synced_and_dirty(self, mock_run: unittest.mock.MagicMock) -> None:
        mock_run.side_effect = [
            _proc(""),  # git fetch
            _proc("dev\n"),  # branch
            _proc(""),  # status --porcelain (clean)
            _proc("abc1234\n"),  # HEAD
            _proc("abc1234\n"),  # origin/dev
        ]
        status = collect_git_workspace_status(Path("/tmp/repo"), fetch=True)
        self.assertEqual(status.branch, "dev")
        self.assertTrue(status.is_clean)
        self.assertTrue(status.synced_with_origin_dev)

        mock_run.side_effect = [
            _proc("feat/issue-1\n"),
            _proc(" M src/foo.py\n"),
            _proc("def5678\n"),
            _proc("abc1234\n"),
        ]
        dirty_status = collect_git_workspace_status(Path("/tmp/repo"), fetch=False)
        self.assertEqual(dirty_status.branch, "feat/issue-1")
        self.assertFalse(dirty_status.is_clean)
        self.assertFalse(dirty_status.synced_with_origin_dev)
        self.assertEqual(dirty_status.dirty_files, ["M src/foo.py"])

    @patch("project_manager.inspector.run_cmd")
    def test_collect_batch_issues_by_ids_and_list(self, mock_run: unittest.mock.MagicMock) -> None:
        issue_4 = {
            "number": 4,
            "title": "fix(ui): ajustar margen",
            "body": "Cambio simple en `src/ui.py`",
            "state": "OPEN",
            "url": "https://github.com/JerbilX/Repo/issues/4",
            "labels": [{"name": "n1"}],
        }
        mock_run.return_value = _proc(json.dumps(issue_4))
        issues = collect_batch_issues("JerbilX/Repo", issue_numbers=[4])
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].number, 4)
        self.assertEqual(issues[0].suggested_ceremony, CeremonyLevel.N1)
        self.assertEqual(issues[0].model_profile, ModelProfile.FAST)
        self.assertEqual(issues[0].recommended_model, "Gemini Helium Medium")

        mock_run.return_value = _proc(json.dumps([issue_4]))
        listed = collect_batch_issues("JerbilX/Repo", issue_numbers=None, label="n1")
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0].labels, ["n1"])

    @patch("project_manager.inspector.run_cmd")
    def test_resolve_repo_and_inspect_batch(self, mock_run: unittest.mock.MagicMock) -> None:
        slug, local_path = resolve_repo("JerbilX/Project-Manager-Agent")
        self.assertEqual(slug, "JerbilX/Project-Manager-Agent")
        self.assertIsNone(local_path)

        with self.assertRaises(InspectorError):
            resolve_repo("not_a_valid_slug")

        mock_run.side_effect = [
            _proc(
                json.dumps(
                    [
                        {
                            "number": 2,
                            "title": "feat(api): nuevo endpoint",
                            "body": "### Objetivos Técnicos\n- Endpoint",
                            "state": "OPEN",
                            "url": "https://github.com/JerbilX/Project-Manager-Agent/issues/2",
                            "labels": [],
                        }
                    ]
                )
            ),  # gh issue list
            _proc(
                json.dumps(
                    [
                        {
                            "number": 5,
                            "title": "feat(api): wip",
                            "state": "OPEN",
                            "baseRefName": "dev",
                            "headRefName": "feat/issue-2-api",
                            "url": "https://github.com/JerbilX/Project-Manager-Agent/pull/5",
                        }
                    ]
                )
            ),  # gh pr list
            _proc(
                json.dumps(
                    [
                        {
                            "number": 3,
                            "title": "v0.2.0",
                            "description": "Roadmap foundations",
                            "open_issues": 4,
                            "closed_issues": 2,
                        }
                    ]
                )
            ),  # gh api milestones
            _proc("", returncode=1),  # remote CONTRIBUTING.md
            _proc("", returncode=1),  # remote .agents/rules
            _proc("", returncode=1),  # remote docs/adr
            _proc("", returncode=1),  # remote docs/ROADMAP.md
            _proc("", returncode=1),  # remote ROADMAP.md
            _proc(
                json.dumps(
                    [
                        {"type": "file", "name": "check.yml"},
                        {"type": "file", "name": "close-issues-on-dev.yml"},
                    ]
                )
            ),  # remote .github/workflows
        ]
        bundle = inspect_batch("JerbilX/Project-Manager-Agent", fetch=False)
        self.assertEqual(bundle.repo, "JerbilX/Project-Manager-Agent")
        self.assertEqual(len(bundle.issues), 1)
        self.assertEqual(bundle.issues[0].suggested_ceremony, CeremonyLevel.N2)
        self.assertEqual(bundle.issues[0].model_profile, ModelProfile.FAST)
        self.assertEqual(bundle.issues[0].recommended_model, "Gemini Helium Medium")
        serialized_issue = bundle.to_dict()["issues"][0]
        self.assertEqual(serialized_issue["model_profile"], "fast")
        self.assertEqual(serialized_issue["recommended_model"], "Gemini Helium Medium")
        self.assertEqual(len(bundle.open_prs), 1)
        self.assertEqual(bundle.open_prs[0].number, 5)
        self.assertEqual(
            bundle.milestones,
            [
                MilestoneInfo(
                    number=3,
                    title="v0.2.0",
                    description="Roadmap foundations",
                    open_issues=4,
                    closed_issues=2,
                )
            ],
        )
        self.assertIsNone(bundle.roadmap_path)
        self.assertEqual(bundle.roadmap_headings, [])
        self.assertTrue(bundle.has_check_workflow)
        self.assertTrue(bundle.has_close_issues_on_dev_workflow)
        self.assertTrue(bundle.has_dev_branch)
        self.assertEqual(bundle.recommended_order, [2])
        self.assertEqual(bundle.adr_review_issues, [])
        self.assertEqual(bundle.file_collisions, {})
        self.assertEqual(bundle.dependency_cycles, [])

    @patch("project_manager.inspector.run_cmd")
    def test_collect_open_milestones_parses_and_sorts(self, mock_run: unittest.mock.MagicMock) -> None:
        mock_run.return_value = _proc(
            json.dumps(
                [
                    {"number": 2, "title": "v0.2.0", "description": None, "open_issues": 1, "closed_issues": 0},
                    {"number": 1, "title": "v0.1.0", "description": "Base", "open_issues": 0, "closed_issues": 3},
                ]
            )
        )
        milestones = collect_open_milestones("JerbilX/Repo")
        self.assertEqual([m.number for m in milestones], [1, 2])
        self.assertEqual(milestones[0].description, "Base")
        self.assertEqual(milestones[1].description, "")
        self.assertEqual(mock_run.call_args.args[0], ["gh", "api", "repos/JerbilX/Repo/milestones?state=open"])

        mock_run.return_value = _proc("", returncode=1)
        self.assertEqual(collect_open_milestones("JerbilX/Repo"), [])

    def test_collect_roadmap_local_paths_and_headings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(collect_roadmap("JerbilX/Repo", root), (None, ""))

            (root / "ROADMAP.md").write_text("# Fallback\n", encoding="utf-8")
            self.assertEqual(collect_roadmap("JerbilX/Repo", root), ("ROADMAP.md", "# Fallback\n"))

            docs_dir = root / "docs"
            docs_dir.mkdir()
            roadmap_text = (
                "# Roadmap\n\n"
                "## Hito 1: Inspección\n"
                "Detalle\n"
                "### Entregables\n"
                "```markdown\n## No heading\n```\n"
                "## Hito 2: Delegación\n"
            )
            (docs_dir / "ROADMAP.md").write_text(roadmap_text, encoding="utf-8")
            path, content = collect_roadmap("JerbilX/Repo", root)
            self.assertEqual(path, "docs/ROADMAP.md")
            self.assertEqual(content, roadmap_text)
            self.assertEqual(
                extract_markdown_headings(content),
                ["Roadmap", "Hito 1: Inspección", "Entregables", "Hito 2: Delegación"],
            )

    def test_collect_workflow_presence_local(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _run_git(root, "init", "-b", "dev")
            _run_git(root, "config", "user.email", "tests@example.com")
            _run_git(root, "config", "user.name", "Tests")
            _run_git(root, "commit", "--allow-empty", "-m", "init")
            self.assertEqual(collect_workflow_presence("JerbilX/Repo", root), (False, False, True))

            wf_dir = root / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            (wf_dir / "pr-policy.yml").write_text("name: policy\n", encoding="utf-8")
            _run_git(root, "add", ".")
            _run_git(root, "commit", "-m", "policy")
            self.assertEqual(collect_workflow_presence("JerbilX/Repo", root), (False, False, True))

            (wf_dir / "ci.yml").write_text("name: ci\n", encoding="utf-8")
            (wf_dir / "check.yaml").write_text("name: check\n", encoding="utf-8")
            _run_git(root, "add", ".")
            _run_git(root, "commit", "-m", "ci and yaml check")
            self.assertEqual(collect_workflow_presence("JerbilX/Repo", root), (False, False, True))

            (wf_dir / "check.yml").write_text("name: check\n", encoding="utf-8")
            _run_git(root, "add", ".")
            _run_git(root, "commit", "-m", "check")
            self.assertEqual(collect_workflow_presence("JerbilX/Repo", root), (True, False, True))

            (wf_dir / "close-issues-on-dev.yml").write_text("name: close\n", encoding="utf-8")
            _run_git(root, "add", ".")
            _run_git(root, "commit", "-m", "close")
            self.assertEqual(collect_workflow_presence("JerbilX/Repo", root), (True, True, True))

    def test_collect_workflow_presence_local_without_dev_branch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _run_git(root, "init", "-b", "main")
            _run_git(root, "config", "user.email", "tests@example.com")
            _run_git(root, "config", "user.name", "Tests")
            wf_dir = root / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            (wf_dir / "check.yml").write_text("name: check\n", encoding="utf-8")
            _run_git(root, "add", ".")
            _run_git(root, "commit", "-m", "check")
            self.assertEqual(collect_workflow_presence("JerbilX/Repo", root), (False, False, False))

    def test_collect_workflow_presence_local_reads_dev_from_other_branch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _run_git(root, "init", "-b", "dev")
            _run_git(root, "config", "user.email", "tests@example.com")
            _run_git(root, "config", "user.name", "Tests")
            wf_dir = root / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            (wf_dir / "check.yml").write_text("name: check\n", encoding="utf-8")
            (wf_dir / "close-issues-on-dev.yml").write_text("name: close\n", encoding="utf-8")
            _run_git(root, "add", ".")
            _run_git(root, "commit", "-m", "dev workflows")

            _run_git(root, "checkout", "-b", "fix/issue-73")
            (wf_dir / "check.yml").unlink()
            (wf_dir / "close-issues-on-dev.yml").unlink()
            (wf_dir / "ci.yml").write_text("name: ci\n", encoding="utf-8")
            self.assertEqual(collect_workflow_presence("JerbilX/Repo", root), (True, True, True))

    def test_collect_workflow_presence_local_ignores_subdirectories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _run_git(root, "init", "-b", "dev")
            _run_git(root, "config", "user.email", "tests@example.com")
            _run_git(root, "config", "user.name", "Tests")
            wf_dir = root / ".github" / "workflows"
            nested_dir = wf_dir / "nested"
            nested_dir.mkdir(parents=True)
            (nested_dir / "check.yml").write_text("name: check\n", encoding="utf-8")
            (nested_dir / "close-issues-on-dev.yml").write_text("name: close\n", encoding="utf-8")
            for name in ("check.yml", "close-issues-on-dev.yml"):
                fake_dir = wf_dir / name
                fake_dir.mkdir()
                (fake_dir / "dummy.yml").write_text("name: dummy\n", encoding="utf-8")
            _run_git(root, "add", ".")
            _run_git(root, "commit", "-m", "nested workflows")
            self.assertEqual(_collect_local_workflow_names(root, "dev"), (set(), True))
            self.assertEqual(collect_workflow_presence("JerbilX/Repo", root), (False, False, True))

    def test_collect_workflow_presence_local_falls_back_to_origin_remote_ref(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _run_git(root, "init", "-b", "main")
            _run_git(root, "config", "user.email", "tests@example.com")
            _run_git(root, "config", "user.name", "Tests")
            wf_dir = root / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            (wf_dir / "check.yml").write_text("name: check\n", encoding="utf-8")
            (wf_dir / "close-issues-on-dev.yml").write_text("name: close\n", encoding="utf-8")
            _run_git(root, "add", ".")
            _run_git(root, "commit", "-m", "dev workflows")
            sha_res = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=root,
                check=True,
                capture_output=True,
                text=True,
            )
            _run_git(root, "update-ref", "refs/remotes/origin/dev", sha_res.stdout.strip())
            _run_git(root, "rm", "-r", ".github")
            _run_git(root, "commit", "-m", "drop workflows on main")

            self.assertEqual(collect_workflow_presence("JerbilX/Repo", root), (True, True, True))

    @patch("project_manager.inspector.run_cmd")
    def test_collect_workflow_presence_remote(self, mock_run: unittest.mock.MagicMock) -> None:
        mock_run.return_value = _proc(
            json.dumps(
                [
                    {"type": "file", "name": "check.yml"},
                    {"type": "file", "name": "pr-policy.yml"},
                ]
            )
        )
        self.assertEqual(collect_workflow_presence("JerbilX/Repo", None), (True, False, True))
        self.assertEqual(
            mock_run.call_args.args[0],
            ["gh", "api", "repos/JerbilX/Repo/contents/.github/workflows?ref=dev"],
        )

        mock_run.return_value = _proc(
            json.dumps(
                [
                    {"type": "file", "name": "ci.yml"},
                    {"type": "file", "name": "check.yaml"},
                ]
            )
        )
        self.assertEqual(collect_workflow_presence("JerbilX/Repo", None), (False, False, True))

        mock_run.return_value = _proc(
            json.dumps(
                [
                    {"type": "file", "name": "close-issues-on-dev.yaml"},
                ]
            )
        )
        self.assertEqual(collect_workflow_presence("JerbilX/Repo", None), (False, True, True))

        mock_run.side_effect = [
            _proc("", returncode=1),
            _proc("{}"),
        ]
        self.assertEqual(collect_workflow_presence("JerbilX/Repo", None), (False, False, True))
        self.assertEqual(
            mock_run.call_args.args[0],
            ["gh", "api", "repos/JerbilX/Repo/branches/dev"],
        )

        mock_run.side_effect = None
        mock_run.return_value = _proc("", returncode=1)
        self.assertEqual(collect_workflow_presence("JerbilX/Repo", None), (False, False, False))


class TestBatchPlanning(unittest.TestCase):
    """Tests for deterministic topological sorting, ADR priority, cycles, and file collisions."""

    @staticmethod
    def _issue(
        number: int,
        ceremony: CeremonyLevel = CeremonyLevel.N1,
        requires_adr: bool = False,
        files: list[str] | None = None,
        deps: list[int] | None = None,
    ) -> BatchIssue:
        return BatchIssue(
            number=number,
            title=f"Issue #{number}",
            body="",
            state="OPEN",
            url=f"https://github.com/JerbilX/Repo/issues/{number}",
            suggested_ceremony=ceremony,
            requires_adr_review=requires_adr,
            referenced_files=files or [],
            depends_on_issues=deps or [],
        )

    def test_topological_order_chained_dependencies_and_external_deps(self) -> None:
        issues = [
            self._issue(1, deps=[2]),
            self._issue(2, deps=[3, 999]),  # 999 is outside batch
            self._issue(3),
        ]
        plan = plan_batch_execution(issues)
        self.assertEqual(plan.recommended_order, [3, 2, 1])
        self.assertEqual(plan.dependency_cycles, [])

    def test_prioritizes_n2_adr_review_and_lowest_issue_tiebreak(self) -> None:
        issues = [
            self._issue(2, ceremony=CeremonyLevel.N1, requires_adr=False),
            self._issue(5, ceremony=CeremonyLevel.N2, requires_adr=False),
            self._issue(8, ceremony=CeremonyLevel.N2, requires_adr=True),
            self._issue(4, ceremony=CeremonyLevel.N2, requires_adr=True, deps=[2]),
            self._issue(1, ceremony=CeremonyLevel.N1, requires_adr=False),
        ]
        plan = plan_batch_execution(issues)
        # 8 is ready N2+ADR -> first; then ready N1s in order 1, 2; 2 unlocks 4 (N2+ADR) before 5
        self.assertEqual(plan.recommended_order, [8, 1, 2, 4, 5])
        self.assertEqual(plan.adr_review_issues, [8, 4])

    def test_detects_dependency_cycles(self) -> None:
        issues = [
            self._issue(10, deps=[11]),
            self._issue(11, deps=[12]),
            self._issue(12, deps=[10]),
            self._issue(15, deps=[12]),
            self._issue(1),
        ]
        plan = plan_batch_execution(issues)
        self.assertEqual(plan.dependency_cycles, [[10, 11, 12]])
        self.assertEqual(plan.recommended_order[0], 1)
        self.assertEqual(set(plan.recommended_order), {1, 10, 11, 12, 15})

    def test_detect_file_collisions(self) -> None:
        issues = [
            self._issue(4, files=["src/models.py", "src/inspector.py"]),
            self._issue(2, files=["src/models.py", "README.md"]),
            self._issue(7, files=["src/inspector.py", "src/cli.py"]),
        ]
        collisions = detect_file_collisions(issues)
        self.assertEqual(
            collisions,
            {
                "src/inspector.py": [4, 7],
                "src/models.py": [2, 4],
            },
        )
        plan = plan_batch_execution(issues)
        self.assertEqual(plan.file_collisions, collisions)

    @patch("project_manager.inspector.collect_workflow_presence")
    @patch("project_manager.inspector.collect_roadmap")
    @patch("project_manager.inspector.collect_governance_docs")
    @patch("project_manager.inspector.collect_open_milestones")
    @patch("project_manager.inspector.collect_open_prs")
    @patch("project_manager.inspector.collect_batch_issues")
    @patch("project_manager.inspector.collect_git_workspace_status")
    @patch("project_manager.inspector.resolve_repo")
    def test_inspect_batch_compact_mode(
        self,
        mock_resolve: unittest.mock.MagicMock,
        mock_git: unittest.mock.MagicMock,
        mock_issues: unittest.mock.MagicMock,
        mock_prs: unittest.mock.MagicMock,
        mock_milestones: unittest.mock.MagicMock,
        mock_gov: unittest.mock.MagicMock,
        mock_roadmap: unittest.mock.MagicMock,
        mock_workflows: unittest.mock.MagicMock,
    ) -> None:
        mock_resolve.return_value = ("JerbilX/Repo", Path("/tmp/repo"))
        mock_git.return_value = None
        mock_milestones.return_value = []
        mock_roadmap.return_value = (None, "")
        mock_workflows.return_value = (True, False, True)
        long_body = "Detalle extenso de la tarea. " * 20
        mock_issues.return_value = [
            BatchIssue(
                number=17,
                title="feat(cli): land and compact",
                body=long_body,
                state="OPEN",
                url="https://github.com/JerbilX/Repo/issues/17",
                suggested_ceremony=CeremonyLevel.N2,
                requires_adr_review=False,
                model_profile=ModelProfile.FAST,
                recommended_model="Gemini Helium Medium",
                referenced_files=["src/project_manager/cli.py"],
            ),
            BatchIssue(
                number=18,
                title="fix(cli): short",
                body="Cuerpo corto.",
                state="OPEN",
                url="https://github.com/JerbilX/Repo/issues/18",
                referenced_files=["src/project_manager/cli.py"],
            ),
        ]
        mock_prs.return_value = []
        mock_gov.return_value = {
            "CONTRIBUTING.md": "# Guide\n" + ("x" * 500),
            "docs/adr/0001.md": "# ADR\n" + ("y" * 300),
        }

        bundle = inspect_batch("/tmp/repo", fetch=False, compact=True)
        self.assertEqual(bundle.recommended_order, [17, 18])
        self.assertEqual(bundle.file_collisions, {"src/project_manager/cli.py": [17, 18]})
        self.assertEqual(bundle.issues[0].suggested_ceremony, CeremonyLevel.N2)
        self.assertEqual(bundle.issues[0].model_profile, ModelProfile.FAST)
        self.assertIn("[truncated,", bundle.issues[0].body)
        self.assertLess(len(bundle.issues[0].body), len(long_body))
        self.assertEqual(bundle.issues[1].body, "Cuerpo corto.")
        self.assertTrue(bundle.governance_docs["CONTRIBUTING.md"].startswith("[omitted in compact mode,"))
        self.assertTrue(bundle.governance_docs["docs/adr/0001.md"].startswith("[omitted in compact mode,"))
        compact_dict = bundle.to_dict()
        self.assertTrue(compact_dict["has_check_workflow"])
        self.assertFalse(compact_dict["has_close_issues_on_dev_workflow"])
        self.assertTrue(compact_dict["has_dev_branch"])

    @patch("project_manager.inspector.collect_workflow_presence")
    @patch("project_manager.inspector.collect_roadmap")
    @patch("project_manager.inspector.collect_governance_docs")
    @patch("project_manager.inspector.collect_open_milestones")
    @patch("project_manager.inspector.collect_open_prs")
    @patch("project_manager.inspector.collect_batch_issues")
    @patch("project_manager.inspector.collect_git_workspace_status")
    @patch("project_manager.inspector.resolve_repo")
    def test_inspect_batch_empty_issues_exposes_milestones_and_roadmap_headings(
        self,
        mock_resolve: unittest.mock.MagicMock,
        mock_git: unittest.mock.MagicMock,
        mock_issues: unittest.mock.MagicMock,
        mock_prs: unittest.mock.MagicMock,
        mock_milestones: unittest.mock.MagicMock,
        mock_gov: unittest.mock.MagicMock,
        mock_roadmap: unittest.mock.MagicMock,
        mock_workflows: unittest.mock.MagicMock,
    ) -> None:
        mock_resolve.return_value = ("JerbilX/Repo", Path("/tmp/repo"))
        mock_git.return_value = None
        mock_issues.return_value = []
        mock_prs.return_value = []
        mock_milestones.return_value = [
            MilestoneInfo(
                number=1,
                title="v0.1.0",
                description="Base",
                open_issues=0,
                closed_issues=5,
            )
        ]
        mock_gov.return_value = {}
        mock_roadmap.return_value = ("docs/ROADMAP.md", "# Roadmap\n## Hito 1\n## Hito 2\n")
        mock_workflows.return_value = (False, False, False)

        bundle = inspect_batch("/tmp/repo", fetch=False, compact=True)
        payload = bundle.to_dict()
        self.assertFalse(payload["has_dev_branch"])
        self.assertEqual(bundle.roadmap_path, "docs/ROADMAP.md")
        self.assertEqual(bundle.roadmap_headings, ["Roadmap", "Hito 1", "Hito 2"])
        self.assertEqual(payload["roadmap_path"], "docs/ROADMAP.md")
        self.assertEqual(payload["roadmap_headings"], ["Roadmap", "Hito 1", "Hito 2"])
        self.assertEqual(payload["milestones"][0]["number"], 1)
        self.assertEqual(payload["milestones"][0]["title"], "v0.1.0")
        self.assertEqual(payload["milestones"][0]["open_issues"], 0)
        self.assertEqual(payload["milestones"][0]["closed_issues"], 5)


if __name__ == "__main__":
    unittest.main()
