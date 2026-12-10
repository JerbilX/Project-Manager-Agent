---
name: project-manager
description: >-
  Orchestrate batches of GitHub Issues end-to-end on `dev` using deterministic
  Git/GitHub gates (`pm-agent`), front-loaded architectural triage, context-isolated
  implementation subagents (`issue-driven-workflow`), fast-path or clean-context
  PR audits (`pr-reviewer` for high-risk changes or explicit Architect request) with `pm-agent land` to `dev`,
  and an end-of-batch quality gate (`codebase-auditor`). ACTIVATE when asked to
  execute a batch/sprint of GitHub Issues, plan and run multiple backlog tickets
  sequentially, or coordinate automated delivery across a repository backlog.
---

# Project-Manager-Agent (`pm-agent`)

Checklist operativo para orquestar lotes de Issues en `dev` adelantando decisiones al inicio (*Front-Loading*).
CLI: `pm-agent` en `$PATH` (fallback: `PYTHONPATH="$HOME/Proyectos-IA-V3/Project-Manager-Agent/src" python3 -m project_manager.cli`).

## Fase 1: Triage y Plan Ejecutivo
1. **Inspección compacta:** `pm-agent inspect <repo_or_path> --issues <id1,id2,...> --compact --out /tmp/pm_inspect.json` (omitir `--issues` con `--label <lbl>` o `"dame al PM"`).
2. **Validar `/tmp/pm_inspect.json`:** consumir `recommended_order`, `adr_review_issues`, `file_collisions`, `dependency_cycles`, `model_profile` (`fast`|`balanced`|`deep`) y `recommended_model`. Validar `N1`/`N2`/`model_profile` si falta `**Model:**`. Si `dependency_cycles` no está vacío, escalar y detener.
3. **Agrupar por dificultad** (menor a mayor, respetando `recommended_order`) y etiquetar modo recomendado:
   - `Ejecutar con PM`: 2–4 `N1` cohesivas o lotes `N2` (3+ / con dependencias o ADR).
   - `Directo en chat`: 1 `N1`, o 1–2 `N2` aisladas sin ADR complejo.
4. **Presentar plan al Arquitecto:** resumen funcional por grupo (**sin `#issue`/`#PR`**), mayor modelo UI del grupo, modo recomendado, decisiones ADR pendientes y opciones numeradas (`1, 2, 3...`). Aguardar elección.
   - Si elige `Directo en chat`: ofrecer resolver *inline* (`issue-driven-workflow`) **y** entregar prompt copiable para chat nuevo limpio (`<repo_or_path>`, `#id` en `recommended_order`, ejecutar `issue-driven-workflow` sin PM).

## Fase 2: Ejecución Secuencial (`gate` + Subagentes + `land`)
- **Definir subagentes una vez** (`define_subagent`, prohibido `TypeName: "self"`):
  - `bounded-implementer` (`EnableWriteTools: true`, `EnableSubagentTools: false`, `EnableMCPTools: false` salvo MCP explícito).
  - `bounded-reviewer` (`EnableWriteTools: true`, `EnableSubagentTools: false`, `EnableMCPTools: false`).
- **Enrutamiento `Model`:** `fast` -> `"flash"` (o `"inherit"` si ya corre en `fast`), `balanced` -> `"inherit"`, `deep` -> `"pro"` (o `"inherit"` si ya corre en `deep`); prohibido `Orchestrator`.
- **Briefing y delegación:** pasar cuerpo/resumen de `/tmp/pm_inspect.json`, `file_collisions` y comando check (sin `gh issue view` ni exploración extra):
  - 1 `N1` trivial (`<= 5–6` turnos): *inline*.
  - 2–4 `N1` cohesivas: 1 `bounded-implementer` secuencial (rama efímera + PR `Closes #<id>` + `pm-agent land` por issue; detener en PR si hay riesgo real).
  - `N2` / `N1` no trivial / `/goal`: `1 subagente = 1 issue`.
- **Ciclo por Issue:**
  1. `pm-agent gate <repo_or_path> --stage pre-task` (exit `0`).
  2. Ejecutar `issue-driven-workflow` Pasos 1–6 (ADR `accepted` si aplica) -> PR a `dev` con `### Verificación` y test (o `No-Test-Reason:`).
  3. Pre-merge: *Fast-Path* por defecto (checks 100% + `### Verificación` + test o `No-Test-Reason:` -> omitir `pr-reviewer`). Invocar `bounded-reviewer` (`pr-reviewer`) solo ante riesgo real (arquitectura, persistencia/esquemas, seguridad/protocolos) o pedido explícito, con paridad estricta al `**Model:**` de la Issue (`"flash"` si es `fast`, `"inherit"`/`"pro"` solo si es `balanced`/`deep`, sin heredar un modelo superior de la UI). Ante `REQUEST_CHANGES`, reutilizar el mismo `bounded-reviewer` (`conversationId`) vía `send_message` para verificar el commit delta y estado de checks (máx 2 ciclos; escalar modelo únicamente si rebota en un segundo ciclo).
  4. `pm-agent land <repo_or_path> --issue <id> --pr <pr_id> [--wait]` (`--wait` si existe `.github/workflows/check.yml`).

## Fase 3: Cierre y Quality Gate
1. Si hay al menos una `N2` o pedido explícito: `codebase-audit scan <repo_path> --run-checks --out /tmp/pm_batch_audit.json` (omitir en 100% `N1`; no re-correr checks manualmente).
2. `pm-agent batch-summary <repo_or_path> --issues <id1,id2,...> --format markdown` y `rm -f /tmp/pm_inspect.json /tmp/pm_batch_audit.json`.
3. Reportar entrega funcional en `dev` y hallazgos (sin saturar con IDs). Nunca promover `dev -> main` automáticamente.

## Modos Especiales (`references/special-modes.md`)
- **Épica / Idea (`create-batch`):** `pm-agent create-batch <repo_or_path> --spec /tmp/batch_spec.json --out /tmp/pm_epic_preview.json` (`--dry-run` default) -> aprobación -> `--confirm --out /tmp/pm_epic_created.json` -> limpiar y ejecutar Fases 2–3.
- **Post-Auditoría (`ingest-audit`):** `pm-agent ingest-audit <repo_or_path> --report /tmp/audit_report.json --min-priority HIGH --out /tmp/pm_audit_preview.json` -> aprobación -> `--confirm --out /tmp/pm_audit_created.json` -> limpiar y ejecutar Fases 2–3.
