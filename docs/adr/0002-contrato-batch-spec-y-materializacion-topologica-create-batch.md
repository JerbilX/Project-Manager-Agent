---
status: accepted
date: 2026-12-01
decision-makers: [JerbilX, Antigravity]
supersedes: []
superseded-by: []
---

# 0002 - Contrato Declarativo `batch_spec.json` y Materialización Topológica en Modo Épica (`create-batch`)

## Contexto y Planteamiento del Problema
`ADR-0001` definió en el roadmap evolutivo `v0.2.0+` el **Modo Épica / Idea**: permitir que el Staff Technical PM desglose un requerimiento de alto nivel en múltiples GitHub Issues atómicas coherentes (con nivel de ceremonia, criterios de aceptación y grafo de dependencias), presente una única propuesta ejecutiva al Arquitecto (*Front-Loading Executive Decisions*) y materialice el lote en GitHub listo para ejecutar la Fase 2.

Si el agente LLM creara cada ticket manualmente invocando `gh issue create` de forma imperativa:
1. No existe validación determinista previa de formato Conventional Commits, secciones obligatorias `N2` ni ausencia de ciclos antes de mutar GitHub.
2. Las dependencias cruzadas entre tareas del lote aún no tienen números reales `#<id>` en el momento de diseñar la épica, obligando a editar cuerpos a posteriori o mantener mapas manuales propensos a error.
3. Un fallo o rechazo parcial a mitad de creación ensucia el backlog remoto.

## Impulsores de la Decisión (Decision Drivers)
* **Separación Razonamiento LLM vs. Invariantes por Código (`ADR-0001`):** El agente razona la descomposición funcional en un artefacto declarativo; `pm-agent` valida esquema, invariantes `issue-driven-workflow` y aciclicidad del DAG con Python `>=3.11` stdlib y cero dependencias externas.
* **Reconstrucción Stateless del Grafo en GitHub:** `pm-agent inspect` debe reconocer las dependencias, ceremonia y perfil de modelo directamente desde los tickets creados, sin archivos de estado locales ni APIs propietarias de GitHub Sub-issues o Projects v2.
* **Gate Seguro de Mutación Remota:** Previsualización determinista por defecto (`--dry-run`) y creación remota restringida explícitamente a `--confirm` tras la aprobación ejecutiva del Arquitecto.

## Opciones Consideradas
* **Opción 1: Contrato declarativo `batch_spec.json` con claves simbólicas + CLI determinista `pm-agent create-batch` (`--dry-run` / `--confirm`) e inyección topológica de `Depends on #<id_real>`**
  * *Pro:* Valida el 100% del lote (Conventional Commits, secciones `N2`, claves únicas, DAG sin ciclos ni referencias rotas) antes de tocar GitHub; traduce `depends_on_keys` a `Depends on #<id_real>` e inyecta `**Ceremony:**` / `**Model:**` al crear en orden topológico; 100% compatible con `pm-agent inspect` sin estado local.
  * *Contra:* Si `gh issue create` falla por red a mitad de un `--confirm`, los primeros tickets topológicos ya habrán sido creados en GitHub (mitigado validando todo el spec y el repositorio antes de la primera llamada remota).
* **Opción 2: Creación manual imperativa de `gh issue create` por el agente coordinador sin subcomando CLI**
  * *Pro:* No requiere nuevo módulo en `src/project_manager/`.
  * *Contra:* Frágil ante errores de formato, omisión de secciones `N2`, ciclos de dependencia y resolución manual de IDs reales entre tickets dependientes.
* **Opción 3: Persistencia local de grafos de épica (`.pm_state.json`) o APIs GraphQL de GitHub Sub-issues / Projects**
  * *Pro:* Metadatos nativos de jerarquía en la UI de GitHub.
  * *Contra:* Introduce estado local huérfano o acoplamiento a permisos/esquemas GraphQL no portables entre repositorios, violando YAGNI y el diseño stateless de `pm-agent inspect`.

## Decisión Adoptada
Opción elegida: **"Opción 1: Contrato declarativo `batch_spec.json` con claves simbólicas + CLI determinista `pm-agent create-batch` (`--dry-run` / `--confirm`) e inyección topológica de `Depends on #<id_real>`"**, estructurada en:

1. **Contrato JSON (`batch_spec.json`):** Objeto raíz con lista `"issues"` (y metadato opcional `"epic"`) o lista JSON de nivel superior, donde cada ítem declara `key` (identificador simbólico único, ej. `"T1"`), `title` (Conventional Commits válido), `ceremony` (`"N1"` | `"N2"`), `body` (exigiendo `### Contexto / Problema`, `### Objetivos Técnicos` y `### Criterios de Aceptación` cuando `ceremony == "N2"`), `labels` opcionales y `depends_on_keys` opcionales.
2. **Validación y Ordenamiento Topológico Determinista:** Algoritmo de Kahn desempatando por orden de aparición en el spec, rechazando con código de salida `!= 0` propiedades desconocidas en raíz o ítems, claves duplicadas, auto-dependencias, claves inexistentes y ciclos.
3. **Gate de Mutación (`--dry-run` vs. `--confirm`):**
   - Por defecto (`--dry-run`), `pm-agent create-batch <repo_or_path> --spec <batch_spec.json> [--out <path>]` no muta GitHub y emite la previsualización topológica enriquecida (`ceremony`, `model_profile`, `recommended_model`, `requires_adr_review`, `referenced_files`, `rendered_body`).
   - Con `--confirm`, materializa las Issues en orden topológico mediante `gh issue create`, inyectando `Depends on #<id_real>` en el encabezado de cada Issue dependiente junto con `**Ceremony:**` y `**Model:**`, devolviendo `created_issue_numbers` y `recommended_order` listos para `pm-agent inspect` y la Fase 2.

### Consecuencias
* **Positivas:**
  * Descomposición de épicas auditable en una sola revisión ejecutiva antes de crear tickets en GitHub.
  * Compatibilidad directa y sin estado intermedio entre `pm-agent create-batch --confirm` y `pm-agent inspect`.
* **Negativas / Trade-offs:**
  * La creación secuencial vía `gh issue create` no es transaccional en GitHub ante cortes de red intermedios; se mitiga ejecutando el 100% de las validaciones de esquema, DAG y resolución de repositorio antes de emitir la primera mutación remota.
