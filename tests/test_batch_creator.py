# Ref: docs/adr/0001-arquitectura-orquestador-lotes-mas-cli-determinista.md
# Ref: docs/adr/0002-contrato-batch-spec-y-materializacion-topologica-create-batch.md
"""Unit tests for project_manager.batch_creator (Epic / Idea Mode)."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_manager.batch_creator import (
    BatchCreateError,
    create_batch_from_spec,
    load_and_validate_batch_spec,
)
from project_manager.inspector import classify_issue, plan_batch_execution, resolve_issue_model
from project_manager.models import BatchIssue, CeremonyLevel, ModelProfile


def _n2_body(extra: str = "Modificar `src/project_manager/cli.py`.") -> str:
    return (
        f"### Contexto / Problema\n{extra}\n\n"
        "### Objetivos Técnicos\n- Implementar contrato determinista.\n\n"
        "### Criterios de Aceptación\n- Suite de tests al 100%."
    )


def _sample_batch_spec() -> dict[str, object]:
    """Return a canonical Epic `batch_spec.json` with out-of-order topological dependencies."""
    return {
        "epic": "Modo Épica create-batch",
        "issues": [
            {
                "key": "T3",
                "title": "docs(readme): documentar subcomando create-batch",
                "ceremony": "N1",
                "body": "Actualizar `README.md` y `src/project_manager/cli.py`.",
                "labels": ["documentation"],
                "depends_on_keys": ["T1", "T2"],
            },
            {
                "key": "T2",
                "title": "feat(cli): exponer subcomando create-batch en pm-agent",
                "ceremony": "N2",
                "body": _n2_body("Conectar `src/project_manager/cli.py` respetando ADR-0001."),
                "labels": ["enhancement"],
                "depends_on_keys": ["T1"],
            },
            {
                "key": "T1",
                "title": "feat(epic): registrar ADR-0002 y modelos base",
                "ceremony": "N2",
                "body": _n2_body(
                    "Documentar `docs/adr/0002-contrato.md` y modelos en `src/project_manager/models.py`."
                ),
                "labels": ["architecture"],
                "depends_on_keys": [],
            },
            {
                "key": "T4",
                "title": "test(epic): agregar pruebas de regresion",
                "ceremony": "N1",
                "body": "**Model:** deep (Neon High / Pro)\nCobertura en `tests/test_batch_creator.py`.",
                "depends_on_keys": ["T1"],
            },
        ],
    }


class TestBatchSpecValidation(unittest.TestCase):
    """Tests for deterministic `batch_spec.json` schema, ceremony, and DAG validation."""

    def _write_spec(self, tmp_dir: str, payload: object) -> Path:
        spec_path = Path(tmp_dir) / "batch_spec.json"
        spec_path.write_text(json.dumps(payload), encoding="utf-8")
        return spec_path

    def test_file_and_root_schema_errors(self) -> None:
        with self.assertRaises(BatchCreateError):
            load_and_validate_batch_spec("/nonexistent/batch_spec.json")

        with tempfile.TemporaryDirectory() as tmp:
            bad_json = Path(tmp) / "broken.json"
            bad_json.write_text("{broken", encoding="utf-8")
            with self.assertRaises(BatchCreateError):
                load_and_validate_batch_spec(bad_json)

            for invalid_root in ("not-a-container", {"epic": "X"}, {"issues": []}, [], [123]):
                with self.assertRaises(BatchCreateError):
                    load_and_validate_batch_spec(self._write_spec(tmp, invalid_root))

            bad_epic = {"epic": 99, "issues": [_sample_batch_spec()["issues"][2]]}  # type: ignore[index]
            with self.assertRaises(BatchCreateError):
                load_and_validate_batch_spec(self._write_spec(tmp, bad_epic))

    def test_rejects_unknown_root_and_item_properties(self) -> None:
        base_item = {
            "key": "T1",
            "title": "fix(cli): ajuste",
            "ceremony": "N1",
            "body": "Cambio puntual.",
        }
        with tempfile.TemporaryDirectory() as tmp:
            unknown_root = {"epic": "X", "extra_field": True, "issues": [base_item]}
            with self.assertRaisesRegex(BatchCreateError, "Unknown property 'extra_field'"):
                load_and_validate_batch_spec(self._write_spec(tmp, unknown_root))

            typo_item = [
                base_item,
                {
                    "key": "T2",
                    "title": "fix(cli): dependiente",
                    "ceremony": "N1",
                    "body": "Otro cambio.",
                    "depends_on": ["T1"],
                },
            ]
            with self.assertRaisesRegex(BatchCreateError, "Unknown property 'depends_on' in item 'T2'"):
                load_and_validate_batch_spec(self._write_spec(tmp, typo_item))

    def test_top_level_list_supported_and_topological_tie_breaker(self) -> None:
        raw_issues = _sample_batch_spec()["issues"]
        with tempfile.TemporaryDirectory() as tmp:
            epic, ordered = load_and_validate_batch_spec(self._write_spec(tmp, raw_issues))
        self.assertEqual(epic, "")
        # T1 unlocks T2 (spec_index 1) and T4 (spec_index 3); T2 unlocks T3 (spec_index 0)
        self.assertEqual([item.key for item in ordered], ["T1", "T2", "T3", "T4"])

    def test_key_and_conventional_commits_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dup_payload = [
                {"key": "T1", "title": "fix: uno", "ceremony": "N1", "body": "ok"},
                {"key": "T1", "title": "fix: dos", "ceremony": "N1", "body": "ok"},
            ]
            with self.assertRaisesRegex(BatchCreateError, "Duplicate issue key 'T1'"):
                load_and_validate_batch_spec(self._write_spec(tmp, dup_payload))

            for bad_key in ("", "   ", None, 10):
                payload = [{"key": bad_key, "title": "fix: uno", "ceremony": "N1", "body": "ok"}]
                with self.assertRaises(BatchCreateError):
                    load_and_validate_batch_spec(self._write_spec(tmp, payload))

            invalid_titles = [
                "Implementar modo epica",
                "Feature: nuevo comando",
                "FEAT(cli): uppercase type",
                "feat(): empty scope",
                "feat:sin-espacio",
                "feat:    ",
                "feat(cli): linea 1\nlinea 2",
            ]
            for bad_title in invalid_titles:
                payload = [{"key": "T1", "title": bad_title, "ceremony": "N1", "body": "ok"}]
                with self.assertRaisesRegex(BatchCreateError, "Conventional Commits"):
                    load_and_validate_batch_spec(self._write_spec(tmp, payload))

    def test_ceremony_and_n2_required_sections(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_ceremony = [{"key": "T1", "title": "fix: x", "ceremony": "N3", "body": "ok"}]
            with self.assertRaisesRegex(BatchCreateError, "ceremony"):
                load_and_validate_batch_spec(self._write_spec(tmp, bad_ceremony))

            missing_n2 = [
                {
                    "key": "T1",
                    "title": "feat(core): nueva pieza",
                    "ceremony": "N2",
                    "body": "### Contexto / Problema\nSolo una seccion.",
                }
            ]
            with self.assertRaisesRegex(BatchCreateError, "Objetivos Técnicos"):
                load_and_validate_batch_spec(self._write_spec(tmp, missing_n2))

            fenced_n2 = [
                {
                    "key": "T1",
                    "title": "feat(core): nueva pieza",
                    "ceremony": "N2",
                    "body": f"Texto fuera de bloque\n```markdown\n{_n2_body()}\n```",
                }
            ]
            with self.assertRaisesRegex(BatchCreateError, "missing required markdown section"):
                load_and_validate_batch_spec(self._write_spec(tmp, fenced_n2))

            conflicting_header = [
                {
                    "key": "T1",
                    "title": "feat(core): conflicto",
                    "ceremony": "N2",
                    "body": f"**Ceremony:** N1\n\n{_n2_body()}",
                }
            ]
            with self.assertRaisesRegex(BatchCreateError, "Conflicting ceremony"):
                load_and_validate_batch_spec(self._write_spec(tmp, conflicting_header))

    def test_milestone_root_item_precedence_and_validation(self) -> None:
        base_item = {
            "key": "T1",
            "title": "fix(cli): ajuste",
            "ceremony": "N1",
            "body": "Cambio puntual.",
        }
        override_item = {
            "key": "T2",
            "title": "fix(cli): override",
            "ceremony": "N1",
            "body": "Otro cambio.",
            "milestone": "v0.3.0",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root_only = {"epic": "X", "milestone": "v0.2.0", "issues": [base_item]}
            _, ordered_root = load_and_validate_batch_spec(self._write_spec(tmp, root_only))
            self.assertEqual(ordered_root[0].milestone, "v0.2.0")

            root_and_override = {
                "epic": "X",
                "milestone": "v0.2.0",
                "issues": [base_item, override_item],
            }
            _, ordered_override = load_and_validate_batch_spec(
                self._write_spec(tmp, root_and_override)
            )
            self.assertEqual(
                [item.milestone for item in ordered_override], ["v0.2.0", "v0.3.0"]
            )

            item_only = [dict(base_item, milestone="v0.4.0")]
            _, ordered_item_only = load_and_validate_batch_spec(self._write_spec(tmp, item_only))
            self.assertEqual(ordered_item_only[0].milestone, "v0.4.0")

            _, ordered_absent = load_and_validate_batch_spec(self._write_spec(tmp, [base_item]))
            self.assertIsNone(ordered_absent[0].milestone)

            for bad_milestone in (10, "", "   ", ["v1.0.0"]):
                bad_root = {"epic": "X", "milestone": bad_milestone, "issues": [base_item]}
                with self.assertRaisesRegex(BatchCreateError, "Invalid 'milestone' in batch spec root"):
                    load_and_validate_batch_spec(self._write_spec(tmp, bad_root))

                bad_item = [dict(base_item, milestone=bad_milestone)]
                with self.assertRaisesRegex(BatchCreateError, "Invalid 'milestone' in item 'T1'"):
                    load_and_validate_batch_spec(self._write_spec(tmp, bad_item))

    def test_dag_rejects_unknown_keys_self_deps_and_cycles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            unknown_dep = [
                {
                    "key": "T1",
                    "title": "fix: uno",
                    "ceremony": "N1",
                    "body": "ok",
                    "depends_on_keys": ["NOPE"],
                }
            ]
            with self.assertRaisesRegex(BatchCreateError, "unknown key 'NOPE'"):
                load_and_validate_batch_spec(self._write_spec(tmp, unknown_dep))

            self_dep = [
                {
                    "key": "T1",
                    "title": "fix: uno",
                    "ceremony": "N1",
                    "body": "ok",
                    "depends_on_keys": ["T1"],
                }
            ]
            with self.assertRaisesRegex(BatchCreateError, "Self-dependency"):
                load_and_validate_batch_spec(self._write_spec(tmp, self_dep))

            cycle_spec = [
                {"key": "T1", "title": "fix: a", "ceremony": "N1", "body": "a", "depends_on_keys": ["T3"]},
                {"key": "T2", "title": "fix: b", "ceremony": "N1", "body": "b", "depends_on_keys": ["T1"]},
                {"key": "T3", "title": "fix: c", "ceremony": "N1", "body": "c", "depends_on_keys": ["T2"]},
                {"key": "T4", "title": "fix: d", "ceremony": "N1", "body": "d", "depends_on_keys": ["T1"]},
            ]
            with self.assertRaises(BatchCreateError) as ctx:
                load_and_validate_batch_spec(self._write_spec(tmp, cycle_spec))
            self.assertIn("Dependency cycle", str(ctx.exception))
            self.assertIn("T1", str(ctx.exception))
            self.assertNotIn("T4", str(ctx.exception))


class TestBatchCreatorExecution(unittest.TestCase):
    """Tests for `--dry-run` preview, `--confirm` materialization, and `inspect` parity."""

    def _write_spec(self, tmp_dir: str, payload: object) -> Path:
        spec_path = Path(tmp_dir) / "batch_spec.json"
        spec_path.write_text(json.dumps(payload), encoding="utf-8")
        return spec_path

    @patch("project_manager.batch_creator.run_cmd")
    def test_dry_run_builds_topological_preview_without_mutating_github(
        self,
        mock_run: unittest.mock.MagicMock,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            spec_path = self._write_spec(tmp, _sample_batch_spec())
            report = create_batch_from_spec(
                "JerbilX/Project-Manager-Agent",
                spec_path=spec_path,
                confirm=False,
            )

        mock_run.assert_not_called()
        self.assertTrue(report.dry_run)
        self.assertEqual(report.epic, "Modo Épica create-batch")
        self.assertEqual(report.topological_order, ["T1", "T2", "T3", "T4"])
        self.assertEqual(report.adr_review_keys, ["T1"])
        self.assertEqual(report.file_collision_keys, {"src/project_manager/cli.py": ["T2", "T3"]})
        self.assertEqual(report.created_issue_numbers, [])
        self.assertTrue(all(item.status == "dry-run" for item in report.items))

        t1, t2, t3, t4 = report.items
        self.assertEqual(t1.model_profile, ModelProfile.BALANCED)
        self.assertTrue(t1.requires_adr_review)
        self.assertEqual(t2.model_profile, ModelProfile.FAST)
        self.assertFalse(t2.requires_adr_review)
        self.assertTrue(t3.rendered_body.startswith("Depends on #<T1>\nDepends on #<T2>\n\n"))
        self.assertEqual(t4.model_profile, ModelProfile.DEEP)
        self.assertIn("**Ceremony:** N1\n**Model:** deep (Neon High / Pro)", t4.rendered_body)

    @patch("project_manager.batch_creator.run_cmd")
    def test_confirm_creates_issues_in_topological_order_and_roundtrips_with_inspect(
        self,
        mock_run: unittest.mock.MagicMock,
    ) -> None:
        mock_run.side_effect = [
            subprocess.CompletedProcess(
                args=[], returncode=0, stdout="https://github.com/JerbilX/Repo/issues/41\n", stderr=""
            ),
            subprocess.CompletedProcess(
                args=[], returncode=0, stdout="https://github.com/JerbilX/Repo/issues/42\n", stderr=""
            ),
            subprocess.CompletedProcess(
                args=[], returncode=0, stdout="https://github.com/JerbilX/Repo/issues/43\n", stderr=""
            ),
            subprocess.CompletedProcess(
                args=[], returncode=0, stdout="https://github.com/JerbilX/Repo/issues/44\n", stderr=""
            ),
        ]

        with tempfile.TemporaryDirectory() as tmp:
            spec_path = self._write_spec(tmp, _sample_batch_spec())
            report = create_batch_from_spec("JerbilX/Repo", spec_path=spec_path, confirm=True)

        self.assertFalse(report.dry_run)
        self.assertEqual(mock_run.call_count, 4)
        self.assertEqual(report.key_to_issue_number, {"T1": 41, "T2": 42, "T3": 43, "T4": 44})
        self.assertEqual(report.created_issue_numbers, [41, 42, 43, 44])
        self.assertEqual(report.recommended_order, [41, 42, 43, 44])
        self.assertEqual(report.adr_review_issues, [41])
        self.assertEqual(report.file_collisions, {"src/project_manager/cli.py": [42, 43]})

        third_cmd = mock_run.call_args_list[2].args[0]
        third_body = third_cmd[third_cmd.index("--body") + 1]
        self.assertTrue(third_body.startswith("Depends on #41\nDepends on #42\n\n"))

        # Verify stateless reconstruction by pm-agent inspect classifiers
        reconstructed: list[BatchIssue] = []
        for item in report.items:
            assert item.issue_number is not None
            ceremony, req_adr, files, deps = classify_issue(
                item.issue_number, item.title, item.rendered_body, item.labels
            )
            profile, rec_model = resolve_issue_model(item.rendered_body, ceremony, req_adr)
            reconstructed.append(
                BatchIssue(
                    number=item.issue_number,
                    title=item.title,
                    body=item.rendered_body,
                    state="OPEN",
                    url=item.issue_url,
                    labels=item.labels,
                    suggested_ceremony=ceremony,
                    requires_adr_review=req_adr,
                    model_profile=profile,
                    recommended_model=rec_model,
                    referenced_files=files,
                    depends_on_issues=deps,
                )
            )
        reconstructed_plan = plan_batch_execution(reconstructed)
        self.assertEqual(reconstructed[2].depends_on_issues, [41, 42])
        self.assertEqual(reconstructed[3].suggested_ceremony, CeremonyLevel.N1)
        self.assertEqual(reconstructed[3].model_profile, ModelProfile.DEEP)
        self.assertEqual(reconstructed_plan.recommended_order, [41, 42, 43, 44])

    @patch("project_manager.batch_creator.run_cmd")
    def test_confirm_passes_milestone_to_gh_issue_create(
        self,
        mock_run: unittest.mock.MagicMock,
    ) -> None:
        spec = {
            "epic": "Epic con milestone",
            "milestone": "v0.2.0",
            "issues": [
                {"key": "T1", "title": "fix(core): base", "ceremony": "N1", "body": "Raiz."},
                {
                    "key": "T2",
                    "title": "fix(core): hija",
                    "ceremony": "N1",
                    "body": "Hija.",
                    "depends_on_keys": ["T1"],
                    "milestone": "v0.3.0",
                },
            ],
        }
        mock_run.side_effect = [
            subprocess.CompletedProcess(
                args=[], returncode=0, stdout="https://github.com/JerbilX/Repo/issues/8\n", stderr=""
            ),
            subprocess.CompletedProcess(
                args=[], returncode=0, stdout="https://github.com/JerbilX/Repo/issues/9\n", stderr=""
            ),
        ]

        with tempfile.TemporaryDirectory() as tmp:
            report = create_batch_from_spec("JerbilX/Repo", self._write_spec(tmp, spec), confirm=True)

        self.assertEqual([item.milestone for item in report.items], ["v0.2.0", "v0.3.0"])
        root_cmd = mock_run.call_args_list[0].args[0]
        override_cmd = mock_run.call_args_list[1].args[0]
        self.assertEqual(root_cmd[root_cmd.index("--milestone") + 1], "v0.2.0")
        self.assertEqual(override_cmd[override_cmd.index("--milestone") + 1], "v0.3.0")

    @patch("project_manager.batch_creator.run_cmd")
    def test_milestone_absent_omits_flag_from_gh_issue_create(
        self,
        mock_run: unittest.mock.MagicMock,
    ) -> None:
        spec = [
            {"key": "T1", "title": "fix(core): sin milestone", "ceremony": "N1", "body": "Raiz."}
        ]
        mock_run.side_effect = [
            subprocess.CompletedProcess(
                args=[], returncode=0, stdout="https://github.com/JerbilX/Repo/issues/10\n", stderr=""
            )
        ]

        with tempfile.TemporaryDirectory() as tmp:
            report = create_batch_from_spec("JerbilX/Repo", self._write_spec(tmp, spec), confirm=True)

        self.assertIsNone(report.items[0].milestone)
        self.assertNotIn("--milestone", mock_run.call_args_list[0].args[0])

    @patch("project_manager.batch_creator.run_cmd")
    def test_confirm_gh_failure_raises_batch_create_error(
        self,
        mock_run: unittest.mock.MagicMock,
    ) -> None:
        from project_manager.inspector import InspectorError

        mock_run.side_effect = InspectorError("network timeout")
        with tempfile.TemporaryDirectory() as tmp:
            spec_path = self._write_spec(tmp, _sample_batch_spec())
            with self.assertRaisesRegex(BatchCreateError, "Failed to create GitHub issue"):
                create_batch_from_spec("JerbilX/Repo", spec_path=spec_path, confirm=True)

    @patch("project_manager.batch_creator.run_cmd")
    def test_confirm_injects_depends_on_despite_prefix_collision_and_fences(
        self,
        mock_run: unittest.mock.MagicMock,
    ) -> None:
        spec = [
            {
                "key": "T1",
                "title": "fix(core): base issue",
                "ceremony": "N1",
                "body": "Tarea raiz.",
            },
            {
                "key": "T2",
                "title": "fix(core): prefix collision with #41",
                "ceremony": "N1",
                "body": "Depends on #41\n\nNo debe omitir #4 por prefijo de #41.",
                "depends_on_keys": ["T1"],
            },
            {
                "key": "T3",
                "title": "fix(core): fenced mention of #4",
                "ceremony": "N1",
                "body": "Ejemplo:\n```markdown\nDepends on #4\n```\nCuerpo real.",
                "depends_on_keys": ["T1"],
            },
            {
                "key": "T4",
                "title": "fix(core): explicit non-fenced #4 already present",
                "ceremony": "N1",
                "body": "Depends on #4\n\nYa declarado fuera de fence.",
                "depends_on_keys": ["T1"],
            },
        ]
        mock_run.side_effect = [
            subprocess.CompletedProcess(
                args=[], returncode=0, stdout="https://github.com/JerbilX/Repo/issues/4\n", stderr=""
            ),
            subprocess.CompletedProcess(
                args=[], returncode=0, stdout="https://github.com/JerbilX/Repo/issues/5\n", stderr=""
            ),
            subprocess.CompletedProcess(
                args=[], returncode=0, stdout="https://github.com/JerbilX/Repo/issues/6\n", stderr=""
            ),
            subprocess.CompletedProcess(
                args=[], returncode=0, stdout="https://github.com/JerbilX/Repo/issues/7\n", stderr=""
            ),
        ]

        with tempfile.TemporaryDirectory() as tmp:
            report = create_batch_from_spec("JerbilX/Repo", self._write_spec(tmp, spec), confirm=True)

        t2_cmd = mock_run.call_args_list[1].args[0]
        t2_body = t2_cmd[t2_cmd.index("--body") + 1]
        self.assertTrue(t2_body.startswith("Depends on #4\n\n"))
        _, _, _, t2_deps = classify_issue(5, report.items[1].title, t2_body, [])
        self.assertEqual(t2_deps, [4, 41])

        t3_cmd = mock_run.call_args_list[2].args[0]
        t3_body = t3_cmd[t3_cmd.index("--body") + 1]
        self.assertTrue(t3_body.startswith("Depends on #4\n\n"))

        t4_cmd = mock_run.call_args_list[3].args[0]
        t4_body = t4_cmd[t4_cmd.index("--body") + 1]
        self.assertEqual(t4_body.count("Depends on #4"), 1)


if __name__ == "__main__":
    unittest.main()
