# Deploying oss-docs-mcp on a server (systemd, no containers) + Open WebUI as code

This is the recipe used in production on a homelab Linux server (Ubuntu, Python 3.14 from the distro, no `uv`). The server runs Open WebUI with local models (qwen2.5 7B on a Tesla P4).
It is written so anyone can repeat it. For laptops and containers see [INTEGRATIONS.md](INTEGRATIONS.md).

## 1. Layout

| Path | What |
|---|---|
| `/opt/oss-docs/src/app` | this repo at a **pinned commit** (`git archive <commit>`). Nothing uncommitted ships. |
| `/opt/oss-docs/venv` | `python3 -m venv` + `pip install --only-binary=:all: --require-hashes -r deploy/requirements.lock` |
| `/etc/oss-docs/oss-docs.env` | `PYTHONPATH=/opt/oss-docs/src/app/src`, `OSS_DOCS_HOME=/var/lib/oss-docs`, `OSS_DOCS_SOURCES=/opt/oss-docs/src/app/sources`, `OSS_DOCS_MAX_HITS`, `OSS_DOCS_MAX_READ_TOKENS`, `GIT_TERMINAL_PROMPT=0` |
| `/var/lib/oss-docs` | home of the system user `oss-docs`: `oss_docs.db` (SQLite FTS5) and `cache/` (sparse git checkouts) |

The app runs from the source tree via `PYTHONPATH`. No wheel is built, so no unpinned build backend is downloaded. `deploy/requirements.lock` is `uv export --frozen --no-dev --no-emit-project`: the same versions as `uv.lock`, with hashes.

## 2. Units

```ini
# /etc/systemd/system/oss-docs-mcp.service
[Service]
User=oss-docs
EnvironmentFile=/etc/oss-docs/oss-docs.env
ExecStart=/opt/oss-docs/venv/bin/python -m oss_docs_mcp.server --transport streamable-http --host 127.0.0.1 --port ${PUERTO_OSS_DOCS}
Restart=always
ProtectSystem=strict
ProtectHome=yes
ReadWritePaths=/var/lib/oss-docs
```

`oss-docs-sync.service` is a oneshot. It runs `python -m oss_docs_mcp.cli sync` with `Nice=15` and `IOSchedulingClass=idle`, and `oss-docs-sync.timer` fires it weekly.
Sync is incremental: only versions whose content hash changed are reindexed, and versions that fall out of `keep` are pruned. The MCP server keeps serving during a sync.

Bind to **127.0.0.1**. The MCP has no auth and serves public docs only; anything that needs remote access should go through a gateway (for example agentgateway) with auth.

## 3. Install steps (idempotent)

1. Create the system user: `useradd --system --home-dir /var/lib/oss-docs --shell /usr/sbin/nologin oss-docs`, then `install -d -o oss-docs -g oss-docs -m 750 /var/lib/oss-docs`.
2. Ship the code: `git archive <commit> | tar -x -C /opt/oss-docs/src/app`.
3. Build the venv. Rebuild it only when `sha256(deploy/requirements.lock)` or the Python version changes; keep a marker file.
4. Write the env file and the units, then run `daemon-reload` and `enable --now oss-docs-mcp oss-docs-sync.timer`.
5. If there is no index yet, run `systemctl start --no-block oss-docs-sync`. The first full sync of the 6 shipped projects takes a few minutes.
6. Verify with an MCP client: `initialize` → `tools/list` must return 6 tools → `search_docs` must return hits. Then a second run must change nothing.

A full, working implementation of these steps, with `instalar.sh`, `dell-instalar.sh` and `verificar.sh` scripts, lives in the homelab repo as `stacks/oss-docs`.

## 4. Open WebUI as code (no clicking)

Open WebUI ≥ 0.6.31 speaks MCP natively. With `ENABLE_PERSISTENT_CONFIG=false`, its env file is the source of truth:

```bash
ENABLE_TOOL_SERVERS=true
TOOL_SERVER_CONNECTIONS=[{"type":"mcp","url":"http://127.0.0.1:8542/mcp","auth_type":"none","key":"",
  "config":{"enable":true,"access_grants":[{"principal_type":"user","principal_id":"*","permission":"read"}]},
  "info":{"id":"oss-docs","name":"Docs OSS de infra IA","description":"..."}}]
```

The tool id becomes `server:mcp:oss-docs`. Create the model through the API. This is what the homelab `alta_usuarios.py` does, comparing a hash so the step stays idempotent:

```http
POST /api/v1/models/create
{"id": "casa-oss-docs", "base_model_id": "<your base model>", "name": "Docs IA-infra",
 "params": {"system": "<prompt below>", "function_calling": "native", "temperature": 0.2},
 "meta": {"toolIds": ["server:mcp:oss-docs"], "description": "..."},
 "access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}], "is_active": true}
```

If Open WebUI runs in a container *without* host networking, use `http://host.docker.internal:<port>/mcp` and bind the MCP to the bridge IP instead. See INTEGRATIONS.md.

## 5. Small-model notes (qwen2.5 7B, measured)

- **Native function calling is required.** Set `function_calling: native`.
- **Keep the caps low:** `OSS_DOCS_MAX_HITS=6` and `OSS_DOCS_MAX_READ_TOKENS=2500` fit a 16k context.
- **7B models guess.** In testing the model passed `version: "0.20"` (copied from an example in the tool docstring) and `ids: [12345]`. Since 0.1.x:
  - an unknown version falls back to the latest one, with a note;
  - unknown ids return a hint;
  - the docstrings no longer contain version examples.
- **The system prompt should say:**
  1. Search first, in English keywords, with `project=<id>`.
  2. Pass `version` only if the user named one.
  3. Copy ids from the `[brackets]`.
  4. Answer only from what was read, citing the url and `project@version`.

  A working prompt (Spanish) lives in the homelab `stacks/chat-ia/config/chat-ia.yml` → `prompts.oss_docs`.
- **Testing through the API:** with `stream:false`, `/api/chat/completions` returns the `tool_calls`. The browser normally executes them over a websocket, so a test script must execute them against the MCP itself and send the results back. See `probar-oss-docs.py` in the homelab repo.
