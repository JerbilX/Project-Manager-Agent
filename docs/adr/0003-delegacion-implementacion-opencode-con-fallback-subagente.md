---
status: accepted
date: 2026-12-11
decision-makers: [JerbilX, Antigravity]
supersedes: []
superseded-by: []
---

# 0003 - Delegación de Implementación a OpenCode en Fase 2 con Gate Humano y Fallback a Subagente Acotado

## Contexto y Planteamiento del Problema
`ADR-0001` estableció la arquitectura de `Project-Manager-Agent` en tres fases (Triage con `pm-agent inspect`, Ejecución secuencial en `dev` con gates deterministas y Cierre con `codebase-auditor` + `pm-agent batch-summary`), utilizando subagentes `bounded-implementer` de Antigravity para implementar cada tarea de la Fase 2.

Tras la aprobación del `ADR-0003` de `JerbilX/Dotfiles-v3` y el cierre exitoso del piloto de las Fases 4 y 5 (`JerbilX/Dotfiles-v3#90`, 3/3 issues aprobadas en 1 ronda), se requiere actualizar el protocolo de ejecución de la Fase 2 del PM (`JerbilX/Project-Manager-Agent#56`) para delegar la escritura de código a OpenCode mediante el skill `opencode-delegate`, reduciendo el consumo de cuota de Antigravity sin alterar el CLI determinista `pm-agent` ni los gates de calidad (`pr-reviewer`, `pm-agent land`, `codebase-auditor`). Esta decisión complementa `ADR-0001` (`supersedes: []`) para preservar en la gobernanza activa (`should_include_adr`) todas las invariantes del CLI stdlib, Fase 1 y Fase 3.

## Impulsores de la Decisión (Decision Drivers)
* **Ahorro de cuota sin perder gobernanza:** Delegar la edición de código y el relevamiento previo opcional (`analyst`) a OpenCode mientras el coordinador PM en Antigravity conserva el control exclusivo de ramas, commits, PRs, verificación independiente y `pm-agent land`.
* **Preservación de gates deterministas y YAGNI:** Mantener intactos `pm-agent` (`inspect`, `gate`, `land`, `batch-summary`, `create-batch`, `ingest-audit`) y `bounded-reviewer` (`pr-reviewer` por riesgo real), sin acoplar el CLI en Python stdlib al motor de implementación.
* **Cumplimiento del Gate Humano y privacidad (`Dotfiles-v3 ADR-0003`):** Respetar la exclusión mutua de edición, la restricción de privacidad en repositorios privados (salvo acuerdo explícito del Arquitecto), el tope de 3 rondas de corrección, el comentario obligatorio de veredicto por Issue y la prohibición de consumir cuota de Antigravity en silencio ante bloqueos de OpenCode.
* **Aislamiento del contexto coordinador (`ADR-0001`):** Evitar que el agente coordinador PM absorba la implementación *inline* de tareas no triviales cuando se active el fallback en mitad de un lote.

## Opciones Consideradas
* **Opción 1: `opencode-delegate` como implementador primario en Fase 2 + Gate Humano (`Continuar` / `Esperar` / `Frenar`) con fallback a subagente `bounded-implementer`**
  * *Pro:* Reduce el gasto de cuota en el camino feliz con OpenCode, respeta el Gate Humano antes de gastar cuota de Antigravity, protege la ventana de contexto del PM delegando el fallback a `bounded-implementer` si el Arquitecto elige `Continuar`, y mantiene intactos todos los gates (`pm-agent gate`, `pr-reviewer`, `pm-agent land`).
  * *Contra:* El coordinador PM asume la creación de la rama efímera, la verificación local independiente, el comentario de veredicto y el `commit`/`push`/apertura de PR cuando OpenCode completa la edición (ya que OpenCode tiene denegados `git commit`, `git push` y `gh`).
* **Opción 2: Fallback automático silencioso a `bounded-implementer` ante cualquier fallo o agotamiento de 3 rondas de OpenCode**
  * *Pro:* No interrumpe la ejecución desatendida del lote ante *rate limits* de modelos gratuitos.
  * *Contra:* Viola directamente el Gate Humano del `ADR-0003` de `Dotfiles-v3` al consumir cuota de Antigravity en silencio sin autorización del Arquitecto.
* **Opción 3: Gate Humano con fallback *inline* ejecutado por el propio coordinador PM (eliminando `bounded-implementer`)**
  * *Pro:* Simplifica el skill eliminando por completo la definición de `bounded-implementer`.
  * *Contra:* Si OpenCode no está disponible o falla en un lote multi-issue y el Arquitecto elige `Continuar`, implementar *inline* contamina y agota el contexto del coordinador PM, reintroduciendo el riesgo resuelto por `ADR-0001`.

## Decisión Adoptada
Opción elegida: **"Opción 1: `opencode-delegate` como implementador primario en Fase 2 + Gate Humano (`Continuar` / `Esperar` / `Frenar`) con fallback a subagente `bounded-implementer`"**, bajo las siguientes reglas operativas que actualizan la Fase 2 de `ADR-0001`:

1. **Ciclo primario por Issue con `opencode-delegate`:**
   - **Pre-Task Gate y Rama:** El PM verifica `pm-agent gate <repo_or_path> --stage pre-task`, crea la rama efímera desde `origin/dev` (`<feat|fix>/issue-<id>-<slug>`) y valida ADRs (`adr-manager`) si la tarea es `N2` con impacto arquitectónico (manteniendo *inline* únicamente 1 `N1` trivial `<= 5–6` turnos cuando no amerite delegación).
   - **Ejecución aislada en OpenCode:** En `<repo_or_path>` (previa verificación de repositorio público o autorización explícita del Arquitecto si es privado), el PM puede invocar `analyst` en tareas `N2` o de alcance difuso y luego ejecuta `opencode run --standalone --agent dev --title "Issue #<id>" "<orden de 4 bloques>"` (o con `--session ses_...` válido, ya que OpenCode exige prefijo `ses`), pasando resumen/criterios de `/tmp/pm_inspect.json`, `file_collisions`, ADRs aplicables y comando de verificación. Mientras OpenCode ejecuta, el PM no edita archivos del repositorio.
   - **Verificación independiente, rondas y veredicto:** Al finalizar OpenCode, el PM inspecciona `git status`/`git diff`, ejecuta de forma independiente los checks locales del repositorio y gestiona hasta **3 rondas de corrección** reutilizando el `ses_...` de la sesión (`opencode --standalone session list` o `--session <ses_id>`). Siempre registra el comentario `### Veredicto de Delegación (OpenCode)` en la Issue.
   - **Entrega Git/GitHub:** Tras aprobar la verificación local, el PM realiza el bump de versión (si aplica), `commit`, `push` y apertura del PR hacia `dev` con `### Verificación` y evidencia de tests (o `No-Test-Reason:`).
2. **Gate Humano y Fallback a `bounded-implementer`:**
   - Si OpenCode no está disponible (`command -v opencode`), falla (error de CLI, *rate limit*/cuota o bloqueo) o agota las 3 rondas de corrección, el PM **no toma el control en silencio**: pausa el lote, informa al Arquitecto el motivo, `git diff --stat` y el último error observado, y presenta las tres opciones del Gate Humano (`Continuar`, `Esperar` o `Frenar`).
   - Si el Arquitecto elige **`Continuar`**, el PM define/invoca perezosamente (`lazy`) el subagente limpio `bounded-implementer` (`define_subagent`, prohibido `TypeName: "self"`, respetando el enrutamiento de `Model` según `model_profile` de la Issue) para completar la implementación y apertura del PR sin contaminar el contexto del coordinador, registrando `Tomado por Antigravity (autorizado)` en el comentario de veredicto.
3. **Invariabilidad de Auditoría Pre-Merge y `land`:**
   - Se mantienen sin cambios el *Fast-Path* por defecto, la auditoría imparcial con `bounded-reviewer` (`pr-reviewer`) ante riesgo real o pedido explícito (corrigiendo eventuales `REQUEST_CHANGES` en la misma sesión `--session <ses_id>` de OpenCode o en `bounded-implementer` si ya operaba en fallback, máx. 2 ciclos), la integración determinista con `pm-agent land` y el cierre de Fase 3 (`codebase-auditor` + `pm-agent batch-summary`).

### Consecuencias
* **Positivas:**
  * Elimina la creación sistemática de subagentes implementadores de Antigravity en cada lote, trasladando el grueso de la codificación a OpenCode con trazabilidad empírica por Issue (comentarios de veredicto).
  * Conserva intactos los mecanismos de seguridad y calidad de `ADR-0001` (`pm-agent gate`, `pr-reviewer`, `pm-agent land`, `codebase-auditor`) y el aislamiento del coordinador PM cuando se requiere fallback autorizado.
* **Negativas / Trade-offs:**
  * Un corte de cuota o fallo en OpenCode durante un lote pausa la ejecución en el Gate Humano hasta que el Arquitecto elija `Continuar`, `Esperar` o `Frenar`, priorizando el control explícito de cuota sobre la autonomía silenciosa.
