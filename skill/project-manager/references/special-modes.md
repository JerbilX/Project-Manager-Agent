# Modos Especiales de `pm-agent`

## Ciclo del Roadmap y Milestones
`pm-agent inspect` expone `milestones` (`number`, `title`, `description`, `open_issues`, `closed_issues` de Milestones abiertos, también con `--compact`), `roadmap_path` (`docs/ROADMAP.md` con fallback `ROADMAP.md`, `null` si no existe) y `roadmap_headings` (encabezados del roadmap cuando `issues` está vacío).

1. **Sin roadmap ni Milestones (`roadmap_path: null` y `milestones: []`):** guiar al Arquitecto para definir hitos, redactar `docs/ROADMAP.md` y crear los Milestones en GitHub; luego re-inspeccionar.
2. **Roadmap sin Issues (`roadmap_path` presente e `issues: []`):** cruzar `milestones` (avance `open_issues`/`closed_issues`) con `roadmap_headings` para identificar el próximo hito pendiente y proponer desglosarlo con `pm-agent create-batch` (Modo Épica).
3. **Cierre de lote (Fase 3):** verificar si el avance del lote requiere actualizar `docs/ROADMAP.md`; si aplica, proponer el ajuste en `dev` (nunca directo en `main`).

## Modo Épica / Idea (`pm-agent create-batch`)
Para desglosar un requerimiento de alto nivel en múltiples GitHub Issues atómicas (ver `ADR-0002`):

1. **Especificación y Previsualización (`--dry-run` por defecto):**
   - Inspeccionar el repo (`pm-agent inspect <repo_or_path> --compact`).
   - Escribir `/tmp/batch_spec.json` (`{"epic": "...", "issues": [...]}`) donde cada ítem define: `key`, `title` (Conventional Commits), `ceremony` (`"N1"`|`"`N2"`), `body` (con `### Contexto / Problema`, `### Objetivos Técnicos`, `### Criterios de Aceptación` en `N2`), `labels`, `depends_on_keys` y `milestone` opcional.
   - `milestone` (opcional) es el título exacto de un milestone ya existente en el repositorio. Puede declararse a nivel raíz del objeto `batch_spec` (se aplica a todos los ítems) y/o por ítem; el `milestone` del ítem tiene precedencia sobre el de la raíz. Al materializar con `--confirm` se traduce en `--milestone <valor>` de `gh issue create`; si no se declara en ninguna capa, no se envía la bandera.
   - Validar DAG sin crear tickets:
     ```bash
     pm-agent create-batch <repo_or_path> --spec /tmp/batch_spec.json --out /tmp/pm_epic_preview.json
     ```
   - Presentar al Arquitecto una única revisión ejecutiva: `topological_order`, `ceremony`, `model_profile` / `recommended_model`, `file_collision_keys` y `adr_review_keys`.
2. **Materialización (`--confirm`) y Ejecución:**
   - Tras aprobación explícita, crear Issues en orden topológico (inyecta `Depends on #<id>`, `**Ceremony:**` y `**Model:**`):
     ```bash
     pm-agent create-batch <repo_or_path> --spec /tmp/batch_spec.json --confirm --out /tmp/pm_epic_created.json
     ```
   - Limpiar `/tmp/batch_spec.json`, `/tmp/pm_epic_preview.json`, `/tmp/pm_epic_created.json` y ejecutar Fases 2–3 en `recommended_order`.

## Modo Post-Auditoría (`pm-agent ingest-audit`)
Para convertir un `audit_report.json` de `codebase-auditor` en un lote de remediación en `dev`:

1. **Previsualización (`--dry-run` por defecto):**
   ```bash
   pm-agent ingest-audit <repo_or_path> --report /tmp/audit_report.json --min-priority HIGH --out /tmp/pm_audit_preview.json
   ```
   Presentar hallazgos de `/tmp/pm_audit_preview.json` (`HIGH` → `MEDIUM` → `LOW`, archivos/símbolos, `ceremony`, `model_profile` / `recommended_model` y revisión de ADR).
2. **Materialización (`--confirm`) y Ejecución:**
   ```bash
   pm-agent ingest-audit <repo_or_path> --report /tmp/audit_report.json --min-priority HIGH --confirm --out /tmp/pm_audit_created.json
   ```
   Limpiar `/tmp/pm_audit_preview.json`, `/tmp/pm_audit_created.json` y ejecutar Fases 2–3 en `recommended_order`.
