---
name: project-manager
description: >-
  Orchestrate batches of GitHub Issues end-to-end on `dev` using deterministic
  Git/GitHub gates (`pm-agent`), front-loaded architectural triage, per-Issue
  implementation delegated to OpenCode (`opencode-delegate`, ADR-0003) with a
  human-gated fallback to context-isolated `bounded-implementer` subagents, fast-path
  or clean-context PR audits (`pr-reviewer` for high-risk changes or explicit Architect request)
  with `pm-agent land` to `dev`, and an end-of-batch quality gate (`codebase-auditor`).
  ACTIVATE when asked to execute a batch/sprint of GitHub Issues, plan and run
  multiple backlog tickets sequentially, or coordinate automated delivery across a
  repository backlog.
---

# Project-Manager-Agent (`pm-agent`)

Checklist operativo para orquestar lotes de Issues en `dev` adelantando decisiones al inicio (*Front-Loading*).
CLI: `pm-agent` en `$PATH` (fallback: `PYTHONPATH="$HOME/Proyectos-IA-V3/Project-Manager-Agent/src" python3 -m project_manager.cli`).

## Fase 1: Triage y Plan Ejecutivo
1. **Inspección compacta:** `pm-agent inspect <repo_or_path> --issues <id1,id2,...> --compact --out /tmp/pm_inspect.json` (omitir `--issues` con `--label <lbl>` o `"dame al PM"`).
2. **Validar `/tmp/pm_inspect.json`:** consumir `recommended_order`, `adr_review_issues`, `file_collisions`, `dependency_cycles`, `has_check_workflow`, `has_close_issues_on_dev_workflow`, `has_dev_branch`, `model_profile` (`fast`|`balanced`|`deep`) y `recommended_model`. Validar `N1`/`N2`/`model_profile` si falta `**Model:**`. Si `dependency_cycles` no está vacío, escalar y detener.
   - **Workflows estándar (`dev`):** si `has_check_workflow` o `has_close_issues_on_dev_workflow` es `false` en un repositorio con rama `dev`, informarlo en el plan y proponer crear la Issue correspondiente usando la plantilla de `issue-driven-workflow` (`resources/close-issues-on-dev.yml` para el cierre automático en `dev`).
   - **Roadmap y Milestones (`references/special-modes.md`):** si no hay `roadmap_path` ni `milestones`, guiar para definir hitos, redactar `docs/ROADMAP.md` y crear Milestones; si hay roadmap pero `issues: []`, cruzar `milestones` + `roadmap_headings` y proponer desglosar el próximo hito pendiente con `pm-agent create-batch`.
3. **Agrupar por dificultad** (menor a mayor, respetando `recommended_order`) y etiquetar modo recomendado:
   - `Ejecutar con PM`: 2–4 `N1` cohesivas o lotes `N2` (3+ / con dependencias o ADR).
   - `Directo en chat`: 1 `N1`, o 1–2 `N2` aisladas sin ADR complejo.
4. **Presentar plan al Arquitecto:** resumen funcional por grupo (**sin `#issue`/`#PR`**), mayor modelo UI del grupo, modo recomendado, decisiones ADR pendientes y opciones numeradas (`1, 2, 3...`). Aguardar elección.
   - Si elige `Directo en chat`: ofrecer resolver *inline* (`issue-driven-workflow`) **y** entregar prompt copiable para chat nuevo limpio (`<repo_or_path>`, `#id` en `recommended_order`, ejecutar `issue-driven-workflow` sin PM).

## Fase 2: Ejecución Secuencial (`gate` + `opencode-delegate` + `land`)
- **Subagentes (`define_subagent`, prohibido `TypeName: "self"`):**
  - `bounded-reviewer` definido una vez (`EnableWriteTools: true`, `EnableSubagentTools: false`, `EnableMCPTools: false`).
  - `bounded-implementer` definido/invocado perezosamente solo si el Gate Humano autoriza `Continuar` (`EnableWriteTools: true`, `EnableSubagentTools: false`, `EnableMCPTools: false` salvo MCP explícito).
- **Enrutamiento `Model`:** `fast` -> `"flash"` (o `"inherit"` si ya corre en `fast`), `balanced` -> `"inherit"`, `deep` -> `"pro"` (o `"inherit"` si ya corre en `deep`); prohibido `Orchestrator`.
- **Implementador primario por Issue — `opencode-delegate` (ADR-0003):**
  - 1 `N1` trivial (`<= 5–6` turnos): *inline*.
  - Resto (`N2`, `N1` no trivial, `/goal`, lote de 2–4 `N1` cohesivas): 1 Issue = 1 sesión OpenCode `dev`; `analyst` (solo lectura) opcional en `N2` o alcance difuso.
  - Orden de 4 bloques con resumen/criterios de `/tmp/pm_inspect.json`, `file_collisions`, ADRs aplicables y comando check; sin `gh issue view`, exploración extra ni `--model`.
  - Mientras OpenCode corre: exclusión mutua, el PM no edita archivos del repositorio.
- **Ciclo por Issue:**
  1. `pm-agent gate <repo_or_path> --stage pre-task` (exit `0`).
  2. Crear rama efímera desde `origin/dev` (`<feat|fix>/issue-<id>-<slug>`); aplicar `adr-manager` si es `N2` con impacto arquitectónico.
  3. Verificar `command -v opencode` y privacidad (repo público o acuerdo explícito del Arquitecto si es privado).
  4. `opencode run --standalone --agent dev --title "Issue #<id>" "<orden de 4 bloques>"` (`analyst` previo opcional en `N2` o alcance difuso).
  5. Verificación independiente: `git status`/`git diff`, checks locales y auditoría explícita de nivel Staff (diseño, modularidad, escalabilidad y mantenibilidad, no solo checks verdes ni cumplimiento mínimo) sobre el código de OpenCode `dev`; hasta 3 rondas de corrección con `--session <ses_id>` (ID `ses_...` obtenido con `opencode --standalone session list`), manteniendo el Gate Humano si se agotan.
  6. Veredicto: `gh issue comment` con `### Veredicto de Delegación (OpenCode)` (llamada de red pura, sin encadenar `&&`/`;`/`||`).
  7. `commit`, `push` y PR hacia `dev` (`issue-driven-workflow`, `Closes #<id>`) con `### Verificación` y test (o `No-Test-Reason:`).
- **Gate Humano y Fallback (ADR-0003):** si `opencode` no está disponible, falla (error CLI, cuota/rate-limit o bloqueo) o agota las 3 rondas, el PM **no toma el control en silencio**: pausa, reporta motivo + `git diff --stat` + último error y presenta `Continuar` / `Esperar` / `Frenar`. Solo ante `Continuar`, define/invoca perezosamente `bounded-implementer` (enrutado según `model_profile`, sin `Orchestrator`) para aislar el contexto del PM y registra `Tomado por Antigravity (autorizado)` en el veredicto.
- **Pre-merge:** evitar *Fast-Path* ciego sobre implementaciones de OpenCode (reservar *Fast-Path* —checks 100% + `### Verificación` + test o `No-Test-Reason:`— solo para cambios sin OpenCode de bajo riesgo). Invocar `bounded-reviewer` (`pr-reviewer`) ante salidas de OpenCode, riesgo real (arquitectura, persistencia/esquemas, seguridad/protocolos) o pedido explícito usando el perfil base `fast` (o paridad con el `**Model:**` de la Issue; las revisiones con `balanced` se centralizan en el gate opcional pre-release `dev -> main`). Ante `REQUEST_CHANGES`, reutilizar la misma sesión `--session <ses_id>` de OpenCode (o `bounded-implementer` si ya operaba en fallback) y re-auditar con el mismo `bounded-reviewer` (`conversationId`) vía `send_message` (máx 2 ciclos; escalar modelo únicamente si rebota en un segundo ciclo).
- **Land:** `pm-agent land <repo_or_path> --issue <id> --pr <pr_id> [--wait]` (`--wait` si existe `.github/workflows/check.yml`).

## Fase 3: Cierre y Quality Gate
1. Si hay al menos una `N2` o pedido explícito: `codebase-audit scan <repo_path> --run-checks --out /tmp/pm_batch_audit.json` (omitir en 100% `N1`; no re-correr checks manualmente).
2. `pm-agent batch-summary <repo_or_path> --issues <id1,id2,...> --format markdown` y `rm -f /tmp/pm_inspect.json /tmp/pm_batch_audit.json`.
3. Verificar si el avance del lote requiere actualizar `docs/ROADMAP.md`; si aplica, proponer el ajuste en `dev` (`references/special-modes.md`).
4. Reportar entrega funcional en `dev` y hallazgos (sin saturar con IDs). Nunca promover `dev -> main` automáticamente.

## Modos Especiales (`references/special-modes.md`)
- **Épica / Idea (`create-batch`):** `pm-agent create-batch <repo_or_path> --spec /tmp/batch_spec.json --out /tmp/pm_epic_preview.json` (`--dry-run` default) -> aprobación -> `--confirm --out /tmp/pm_epic_created.json` -> limpiar y ejecutar Fases 2–3.
- **Post-Auditoría (`ingest-audit`):** `pm-agent ingest-audit <repo_or_path> --report /tmp/audit_report.json --min-priority HIGH --out /tmp/pm_audit_preview.json` -> aprobación -> `--confirm --out /tmp/pm_audit_created.json` -> limpiar y ejecutar Fases 2–3.
