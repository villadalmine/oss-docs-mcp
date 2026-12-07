# AGENTS.md — `oss-docs-mcp`

- **Rol único:** Servidor MCP de documentación **oficial y versionada** de proyectos OSS de infraestructura IA y Kubernetes (`KServe`, `llm-d`, `SGLang`, `agentgateway`, `Kubeflow`, etc.), sincronizada desde sus repos git / `llms.txt` en SQLite FTS5.
- **Qué NO hace:** No ejecuta labs, no genera temarios de certificación ni indexa libros privados con copyright.
- **Aislamiento:** `standalone: true` (`depends_on: []`). Debe pasar sus tests sin depender de ningún otro repo.
- **Mapa maestro de la plataforma:** `AI-LEARNING/docs/ARQUITECTURA-PLATAFORMA-ABIERTA.md` · `AI-LEARNING/docs/ROADMAP-PLATAFORMA.md`.

## Verificación determinística standalone

```bash
uv run pytest -q tests/                # 34+ tests offline determinísticos
```

## Gobernanza del repo

- **Roadmap y Goals:** [ROADMAP.md](ROADMAP.md)
- **Changelog y Decisiones (ADR):** [CHANGELOG.md](CHANGELOG.md)
- **Estrategia de fuentes:** [docs/STRATEGIES.md](docs/STRATEGIES.md)
