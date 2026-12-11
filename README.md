# Project-Manager-Agent

Orquestador técnico de lotes de GitHub Issues (**Staff Technical PM**) que coordina ejecuciones multi-issue de extremo a extremo sobre `dev`, combinando un CLI determinista en Python stdlib (`pm-agent`) con delegación de implementación a OpenCode (`opencode-delegate`) y aislamiento de contexto por subagentes, e integración nativa con [`issue-driven-workflow`](https://github.com/JerbilX/Dotfiles-v3), [`PR-Reviewer-Agent`](https://github.com/JerbilX/PR-Reviewer-Agent) y [`Codebase-Auditor-Agent`](https://github.com/JerbilX/Codebase-Auditor-Agent).

## Arquitectura y Flujo de Orquestación (`v0.1.0` — Modo Backlog)

Documentado en [`ADR-0001`](docs/adr/0001-arquitectura-orquestador-lotes-mas-cli-determinista.md) y complementado por [`ADR-0003`](docs/adr/0003-delegacion-implementacion-opencode-con-fallback-subagente.md):

1. **Fase 1 — Triage Determinista y Plan de Lote (*Front-Loading Executive Decisions*):**
   - `pm-agent inspect <repo_or_path> [--issues 4,5,6] [--compact]` recolecta estado Git (`branch`, `is_clean`, `synced_with_origin_dev`), especificación completa de las Issues del lote, clasificación preliminar `N1`/`N2`, perfil de modelo `model_profile` (`fast` | `balanced` | `deep`) y modelo concreto sugerido `recommended_model` desde `**Model:** ...` (con fallback Hydrogen-First para issues legadas y validación semántica del PM en issues sin cabecera explícita), dependencias, PRs abiertos y gobernanza local (`docs/adr/` aceptados, `.agents/rules/`, `CONTRIBUTING.md`). Con `--compact`, omite cuerpos completos de `governance_docs` y trunca cuerpos largos de issues preservando todos los metadatos de triage.
   - En modo ejecutivo (`"dame al PM"`), el agente agrupa las tareas de menor a mayor dificultad (sin exponer IDs técnicos de `#issue`/`#PR`), etiqueta cada grupo con su modo recomendado (`Ejecutar con PM` vs `Directo en chat`, ofreciendo ejecución *inline* o un prompt copiable para chat nuevo cuando convenga ir directo), sugiere el **modelo concreto recomendado para la UI** y levanta **al inicio** todas las decisiones ejecutivas o ADRs pendientes para aprobación única del Arquitecto.
2. **Fase 2 — Ejecución por Tarea con Delegación a OpenCode y Auto-Merge a `dev`:**
   - **Pre-Task Gate (`pm-agent gate --stage pre-task`):** Verifica por código que el workspace esté en `dev`, con árbol limpio y sincronizado con `origin/dev`.
   - **Implementación primaria — `opencode-delegate` ([`ADR-0003`](docs/adr/0003-delegacion-implementacion-opencode-con-fallback-subagente.md)):** El PM crea la rama efímera desde `origin/dev` (`<feat|fix>/issue-<id>-<slug>`), aplica `adr-manager` si corresponde en `N2`, verifica disponibilidad (`command -v opencode`) y privacidad (repo público o acuerdo explícito del Arquitecto) y delega **1 Issue = 1 sesión OpenCode `dev`** (`analyst` opcional en `N2` o alcance difuso) mediante `opencode run --standalone --agent dev --title "Issue #<id>" "<orden de 4 bloques>"` (criterios de aceptación, alcance, restricciones/ADRs y comando de verificación). Mantiene *inline* solo `1` tarea `N1` trivial (`<= 5–6` turnos) y respeta la exclusión mutua de edición mientras OpenCode corre.
   - **Verificación independiente y Veredicto:** Al terminar OpenCode, el PM inspecciona `git status`/`git diff`, ejecuta de forma independiente los checks locales, gestiona hasta **3 rondas de corrección** reutilizando la sesión (`--session <ses_id>`) y publica `### Veredicto de Delegación (OpenCode)` en la Issue.
   - **Gate Humano y Fallback:** Ante `opencode` no disponible, fallo (error CLI, cuota/rate-limit o bloqueo) o agotamiento de las 3 rondas, el PM **no toma el control en silencio**: pausa, reporta motivo + `git diff --stat` + último error y ofrece `Continuar` / `Esperar` / `Frenar`. Solo ante `Continuar` define/invoca perezosamente `bounded-implementer` (enrutado según `model_profile`, sin variantes *Orchestrator*) para aislar el contexto del PM y registra `Tomado por Antigravity (autorizado)` en el veredicto.
   - **Enrutamiento de `Model` (fallback y revisor):** `fast` → `"flash"` (o `"inherit"` en sesión *Gemini 4 Hydrogen Medium*), `balanced` → `"inherit"`, `deep` → `"pro"` (o `"inherit"` si la sesión ya corre en `deep`), evitando variantes *Orchestrator* en implementadores.
   - **Auditoría Pre-Merge (`Fast-Path` vs `pr-reviewer` por Riesgo Real):** Por defecto (en `N1` y `N2` mecánicas sin riesgo) cuyos checks locales (`tests` + `linter` + `git diff --stat`) pasen al 100%, se omite `pr-reviewer` y se integra directo con `pm-agent land`. Se reserva `pr-reviewer` (`bounded-reviewer`) **únicamente** para cambios de riesgo real (arquitectura, persistencia/esquemas, seguridad o protocolos) o pedido explícito del Arquitecto, con paridad estricta al `Model` de la Issue.
     - Si devuelve `REQUEST_CHANGES`: corrige en la misma rama efímera (sesión OpenCode `--session <ses_id>` o `bounded-implementer` si ya operaba en fallback) y re-audita (máximo 2 ciclos; si persiste un `BLOCKER`, detiene el lote y escala al Arquitecto).
     - Si devuelve `APPROVE`: ejecuta la integración post-aprobación en un único paso determinista con **`pm-agent land <repo_or_path> --issue <id> --pr <pr_id>`** (Squash Merge a `dev` con `--delete-branch`, cierre explícito de la Issue con `--reason completed`, `git switch dev`, `git pull --prune --ff-only`, limpieza de la rama efímera local si persiste y verificación equivalente a `pm-agent gate --stage post-merge`).
3. **Fase 3 — Quality Gate de Fin de Lote (`codebase-auditor`) y Reporte Ejecutivo:**
   - Ejecuta `codebase-audit scan <repo_path> --run-checks` únicamente cuando el lote incluye al menos una issue `N2` (o bajo pedido explícito del Arquitecto) para verificar que no introdujo monolitos, deriva arquitectónica ni tests rotos (se omite en lotes 100% `N1` ya validados por `pm-agent land`).
   - Genera el reporte ejecutivo con `pm-agent batch-summary <repo_or_path> --issues 4,5,6` listo para que el Arquitecto evalúe la promoción `dev -> main`.

## Requisitos

- Python >= 3.11 (cero dependencias externas de runtime)
- `git` y `gh` CLI autenticado (`gh auth status`)
- [`opencode`](https://opencode.ai) CLI disponible en `$PATH` (`command -v opencode`) para la delegación de Fase 2 (`opencode-delegate`), con los modelos de `dev` / `analyst` parametrizados en `config/opencode.json` (nunca fijados en este repositorio)
- Ecosistema de skills hermanos instalados:
  - [`JerbilX/Dotfiles-v3`](https://github.com/JerbilX/Dotfiles-v3) (`issue-driven-workflow`, `adr-manager` y `opencode-delegate`)
  - [`JerbilX/PR-Reviewer-Agent`](https://github.com/JerbilX/PR-Reviewer-Agent) (`pr-reviewer` / CLI `pr-review`)
  - [`JerbilX/Codebase-Auditor-Agent`](https://github.com/JerbilX/Codebase-Auditor-Agent) (`codebase-auditor` / CLI `codebase-audit`)

## Uso Rápido (CLI `pm-agent`)

```bash
# 1. Fase 1: Inspeccionar un lote de Issues y estado de gobernanza/Git (o --compact para triage rápido)
pm-agent inspect /ruta/al/repo --issues 4,5,6 --out /tmp/pm_inspect.json
pm-agent inspect /ruta/al/repo --issues 4,5,6 --compact

# 2. Fase 2 (Pre-Task Gate): Verificar que local esté en dev, limpio y sincronizado con origin/dev
pm-agent gate /ruta/al/repo --stage pre-task

# 2b. Fase 2 (Delegación): Implementar la Issue en OpenCode sobre la rama efímera (dev/analyst, sin --model)
opencode run --standalone --agent dev --title "Issue 4" "<orden de 4 bloques>"

# 3. Fase 2 (Land Post-Aprobación): Squash merge, cierre de Issue, sync dev, limpieza y post-merge gate
pm-agent land /ruta/al/repo --issue 4 --pr 10 --wait

# 4. Fase 2 (Post-Merge Gate independiente): Verificar cierre de Issue, merge de PR a dev y sincronización local
pm-agent gate /ruta/al/repo --stage post-merge --issue 4 --pr 10

# 5. Fase 3: Generar resumen consolidado del lote (JSON o Markdown)
pm-agent batch-summary /ruta/al/repo --issues 4,5,6 --format markdown

# 6. Modo Post-Auditoría: Previsualizar (--dry-run) o crear (--confirm) lote desde audit_report.json
pm-agent ingest-audit /ruta/al/repo --report /tmp/audit_report.json --min-priority HIGH
pm-agent ingest-audit /ruta/al/repo --report /tmp/audit_report.json --min-priority HIGH --confirm

# 7. Modo Épica / Idea: Validar y previsualizar (--dry-run) o materializar (--confirm) DAG desde batch_spec.json
pm-agent create-batch /ruta/al/repo --spec /tmp/batch_spec.json
pm-agent create-batch /ruta/al/repo --spec /tmp/batch_spec.json --confirm
```

## Instalación del CLI y Registro Declarativo en Antigravity

Instalar el binario `pm-agent` en `~/.local/bin`:
```bash
pip install --user --no-build-isolation --no-deps -e .
```

Registrar el directorio `skill/` de forma declarativa en `~/.gemini/config/skills.json` (gestionado por [`JerbilX/Dotfiles-v3`](https://github.com/JerbilX/Dotfiles-v3)):
```json
{
  "entries": [
    {
      "path": "~/Proyectos-IA-V3/Project-Manager-Agent/skill"
    }
  ]
}
```

## Roadmap Evolutivo (`v0.2.0+`)

- **`v0.1.0` — Modo Backlog (Implementado):** Ejecución orquestada de lotes de GitHub Issues abiertas existentes en un repositorio objetivo (por lista de IDs `--issues`, por `--label` o todas las abiertas).
- **`v0.2.0+` — Modo Post-Auditoría (Implementado):** Ingerir hallazgos priorizados de `codebase-audit` (`audit_report.json`) con `pm-agent ingest-audit`, previsualizar el lote en `--dry-run` (exponiendo `model_profile` y `recommended_model` e inyectando/propagando `**Model:**`), crear las Issues aprobadas con `--confirm` y obtener el `recommended_order` listo para ejecutar la remediación en `dev`.
- **`v0.2.0+` — Modo Épica / Idea (Implementado, [`ADR-0002`](docs/adr/0002-contrato-batch-spec-y-materializacion-topologica-create-batch.md)):** Desglosar un requerimiento de alto nivel en un `batch_spec.json` declarativo (`key`, `title` Conventional Commits, `ceremony` `N1`|`N2`, secciones obligatorias `N2` y `depends_on_keys`), validar aciclicidad y previsualizar el orden topológico en `--dry-run` con `pm-agent create-batch`, y materializar el DAG en GitHub con `--confirm` inyectando `Depends on #<id_real>`, `**Ceremony:**` y `**Model:**` listos para `pm-agent inspect` y la Fase 2.

## Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```
