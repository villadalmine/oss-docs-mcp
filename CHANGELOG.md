# Changelog y Decisiones (ADR) — `oss-docs-mcp`

Formato estándar de la plataforma (`AI-LEARNING/docs/plataforma/ESTANDAR-GOBERNANZA-REPOS.md`).

## [Unreleased] — 2026-12-23
### Corregido (revisión contra la especificación de MCP 2025-11-25)
- **Búsquedas equivocadas durante un sync**: el índice de texto apuntaba a filas ya reemplazadas y devolvía otra página. `oss-docs sync` ahora trabaja sobre una copia y la cambia al final (`store.staged`), con un solo escritor a la vez.
- Los ids de fragmento no se reusan: un id viejo dice «no encontrado» en vez de devolver otro texto.
- El servidor abre el índice en solo lectura y ya no crea ni modifica la base.
- Proyecto, versión, página o id inexistente se devuelve con `isError: true`. En la CLI sale con código 1.
- Hueco del índice: 8 proyectos documentan lo principal en el README de la raíz (time-slicing de NVIDIA, KAI, simulador de llm-d…). Opción nueva `git.root_files`.
### Añadido
- `eval/questions.yaml` y `scripts/retrieval_eval.py`: una pregunta por proyecto; un test exige que toda fuente nueva traiga la suya.
- Herramientas con título y `readOnlyHint`; respuestas solo en texto (antes viajaban dos veces); versión del servidor.
- `oss-docs pull` verifica el sha256 que publica GitHub.
- CI: acciones fijadas por commit y permisos mínimos. El índice semanal parte del anterior, así una fuente que falla no desaparece del release.
- La unidad de systemd de ejemplo escucha en 127.0.0.1 (el servidor no tiene autenticación).

## [2026-12-07 a 2026-12-23]
### Añadido
- 25 fuentes nuevas (2026-12-23), las piezas que usan los labs del curso y faltaban: `kubernetes` (conceptos y tareas, con DRA), `kueue`, `kubeflow-trainer`, `jobset`, `gateway-api`, `cert-manager`,
  `mlflow`, `kagent`, `kmcp`, `agent-substrate`, `agent-sandbox`, `openshell`, `gvisor`, `kata-containers`, `csi-driver-nfs`, `peft`, `transformers`, `trl`, `semantic-router`, `litellm`,
  `prometheus-operator`, `opentelemetry`, `llm-d-inference-sim`, `fake-gpu-operator` y `dra-example-driver`. Cada una se indexó aparte y se comprobaron 4 enlaces al azar.
- Quedan afuera por ahora: GPU Operator y DCGM (su doc vive en `NVIDIA/cloud-native-docs`, en RST) y PyTorch (RST).
- Fuente `nebius-courses` (2026-12-21): cursos de rendimiento de GPU, training e inferencia de Nebius (Apache-2.0, rama `main`, 214 páginas). Material didáctico de terceros, no doc de referencia de un proyecto.
- `AGENTS.md` y `CHANGELOG.md` estandarizados para lectura determinística por humanos y LLMs.
- Registro oficial como fuente `ossdocs` (`standalone: true`, `rag_modes: [lexical, structured]`) en `AI-LEARNING/docs/plataforma/sources.v1alpha1.yaml`.
- Integración en el cliente federado multi-MCP (`tutor_federado.py`) y verificador determinístico (`plataforma_verificar.py --probar`, `34/34 pytest OK`).

## [v0.x] — 2026-11 / 2026-12
### Añadido
- Ingesta git versionada (`docusaurus`, `git_tags`, `branch`) y fallback web (`llms-full.txt`, `llms.txt`, `sitemap`) en SQLite FTS5 con 18 proyectos indexados (`data/oss_docs.db`).
- Servidor MCP con progressive disclosure (`list_projects`, `list_versions`, `search_docs`, `read_chunks`, `whats_new`, `get_page_outline`) y transporte `stdio` + `streamable-http`.

---

## Decisiones (ADR)

### ADR-2026-11-11-git-first-sqlite-fts5 — Ingesta git-first y almacenamiento SQLite FTS5
- **Estado:** vigente
- **Decisión:** Sincronizar documentación directamente desde repos git fijados por tag/commit en SQLite FTS5 (`data/oss_docs.db`) en vez de navegar la web en vivo.
- **Basado en (evidencia/fuente):** `docs/STRATEGIES.md` y `scripts/token_benchmark.py` (reducción 10–30× de tokens vs HTML fetch, resync no-op ~5 s, citas con URL + versión exacta).
- **Alternativas descartadas:** Web search en vivo (no determinístico, mezcla versiones y consume 10–30× más tokens).
- **Reversible:** sí — los fetchers son pluggables por `sources/*.yaml`.
- **Verificación determinística:** `uv run pytest -q tests/` (`34 passed`).

### ADR-2026-12-07-standalone-source-contract — Fuente standalone aislada en plataforma abierta
- **Estado:** vigente
- **Decisión:** Mantener `oss-docs-mcp` 100 % desacoplado (`depends_on: []`) como fuente `public-oss` de verdad oficial (`rag_mode: lexical`).
- **Basado en (evidencia/fuente):** `AI-LEARNING/docs/plataforma/sources.v1alpha1.yaml` y `plataforma_verificar.py --impacto ossdocs`.
- **Alternativas descartadas:** Mezclar libros privados o cursos en la misma DB (violaría separación `public-oss` vs `byo-private`).
- **Reversible:** sí — cambio puramente declarativo en el registro externo.
- **Verificación determinística:** `uv run pytest -q tests/` y `python3 AI-LEARNING/tools/plataforma_verificar.py --probar`.
