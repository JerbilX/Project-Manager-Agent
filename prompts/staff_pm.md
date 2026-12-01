# Protocolo Staff Technical Project Manager

La especificación operativa única (Single Source of Truth) del protocolo de orquestación en 3 fases, definición de subagentes acotados (`bounded-implementer` / `bounded-reviewer` vía `define_subagent`, sin `TypeName: "self"`), umbral `N1` *inline* vs. subagente acotado, enrutamiento de modelos (`Model: "flash"`), *fast-path* `N1`, integración con `pm-agent land` / `inspect --compact`, modo Épica / Idea (`pm-agent create-batch`) y modo Post-Auditoría (`pm-agent ingest-audit`) reside en:

- [`../skill/project-manager/SKILL.md`](../skill/project-manager/SKILL.md)

*(Archivo mantenido como referencia canónica para compatibilidad con [`ADR-0001`](../docs/adr/0001-arquitectura-orquestador-lotes-mas-cli-determinista.md) y [`ADR-0002`](../docs/adr/0002-contrato-batch-spec-y-materializacion-topologica-create-batch.md) sin duplicar el contenido del skill).*
