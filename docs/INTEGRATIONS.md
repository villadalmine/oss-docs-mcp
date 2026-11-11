# Using oss-docs-mcp from Claude Code, Antigravity (agy) and Open WebUI

Two ways to run the server, same 5 tools:

| Transport | Command | Used by |
|---|---|---|
| **stdio** (client spawns it) | `uv --directory <repo> run oss-docs-mcp` | Claude Code, Claude Desktop, agy / Antigravity, Cursor |
| **streamable HTTP** (long-running) | `uv run oss-docs-mcp --transport streamable-http --host 0.0.0.0 --port 8765` → `http://<host>:8765/mcp` | Open WebUI, agentgateway, remote clients |

Before anything: `uv sync && uv run oss-docs sync` (builds `data/oss_docs.db`). Re-run
`oss-docs sync` whenever you want fresh docs (≈5 s when nothing changed).

Below, `REPO=/var/home/dalmine/Nextcloud/Repos/oss-docs-mcp` (adjust to your clone).

---

## 1. Claude Code

```bash
# user scope = available in every project
claude mcp add -s user oss-docs -- uv --directory "$REPO" run oss-docs-mcp
claude mcp list                     # oss-docs: ... ✓ Connected
```

Or only for one repo, committed with it (`.mcp.json` at the repo root, `-s project`):

```json
{ "mcpServers": { "oss-docs": {
    "command": "uv", "args": ["--directory", "/var/home/dalmine/Nextcloud/Repos/oss-docs-mcp", "run", "oss-docs-mcp"] } } }
```

Tools show up as `mcp__oss-docs__search_docs`, `…__read_chunks`, etc. To skip the permission
prompt for these read-only tools, add to `.claude/settings.json`:

```json
{ "permissions": { "allow": ["mcp__oss-docs"] } }
```

Prompt tips: name the project and version, the server instructions do the rest.

> *"With oss-docs: in llm-d 0.9, how is P/D disaggregation configured? Cite URL and version."*

Verified (2026-11-11, Claude Code 2.1.316, headless `claude -p --mcp-config …`): the model
called `search_docs` + `read_chunks` on `llm-d@0.9` and answered citing
`https://llm-d.ai/docs/0.9/...` pages.

Remote/HTTP variant (e.g. server running on the Dell):

```bash
claude mcp add -s user --transport http oss-docs http://srv-t7910:8765/mcp
```

## 2. Antigravity — IDE and `agy` CLI

Both read the same config (`~/.gemini/antigravity/mcp_config.json`). Easiest with the CLI:

```bash
agy mcp add oss-docs -- uv --directory "$REPO" run oss-docs-mcp   # flags go BEFORE the name
agy mcp list                                                      # oss-docs  stdio  enabled
# HTTP variant:
agy mcp add oss-docs http://srv-t7910:8765/mcp
```

Equivalent JSON (Antigravity IDE → Agent panel → `…` → MCP Servers → *View raw config*):

```json
{ "mcpServers": { "oss-docs": {
    "command": "uv", "args": ["--directory", "/var/home/dalmine/Nextcloud/Repos/oss-docs-mcp", "run", "oss-docs-mcp"] } } }
```

Headless check:

```bash
agy -p="Use oss-docs search_docs (project kserve) to explain KServe autoscaling with KEDA. Cite URL and version." < /dev/null
```

Verified (2026-11-11, agy 1.4.3): answered from `kserve@0.21` citing the KEDA autoscaler page.
Note `-p="..."` must carry the prompt with `=`; other flags go before it.

## 3. Open WebUI with a local LLM (Ollama)

### 3.1 Run the HTTP endpoint

```bash
cd "$REPO"
uv run oss-docs-mcp --transport streamable-http --host 0.0.0.0 --port 8765 --max-read-tokens 4000
```

Permanent: `deploy/oss-docs-mcp.service` (systemd `--user` unit, instructions inside).

`--host 0.0.0.0` matters: bound to `127.0.0.1` the SDK only accepts `Host: localhost`, and Open
WebUI in a container calls it as `host.docker.internal`.

**Or everything in containers** (no `host-gateway` needed: same network):

```bash
podman compose -f deploy/compose.yaml up -d     # oss-docs (:8765) + Open WebUI (:3000)
# first start builds the index inside the volume (~2-3 min), or pulls the weekly release
```

Then in Open WebUI use `http://oss-docs:8765/mcp` as the URL below. Image alone:
`podman build -t oss-docs-mcp -f Containerfile . && podman run -p 8765:8765 -v oss-docs-data:/data oss-docs-mcp`.

> Verified (2026-11-11, Podman): empty volume → entrypoint syncs 6 projects → serves; MCP
> `initialize` returns 200 with `Host: oss-docs:8765` and `Host: host.docker.internal:8765`;
> `list_projects` / `whats_new` work over HTTP. Tip: test with `127.0.0.1`, not `localhost` —
> on some hosts `localhost` resolves to IPv6 and rootless port forwarding only listens on IPv4.
> Don't bind-mount your working `data/` with `:U` — it re-owns the files to the container user.

### 3.2 Register it in Open WebUI (native MCP, Open WebUI ≥ 0.6.31)

1. **Admin Panel → Settings → External Tools → `+` (Add connection)**
2. Type: **MCP (Streamable HTTP)**
3. URL: `http://host.docker.internal:8765/mcp`
   - Docker on Linux: start Open WebUI with `--add-host=host.docker.internal:host-gateway`
   - Podman: `http://host.containers.internal:8765/mcp`
   - Server on another machine: `http://<ip-or-name>:8765/mcp`
4. Auth: none (LAN). Save → the 5 tools appear.
5. In a chat (or **Workspace → Models → your model → Tools**) enable **oss-docs**.

### 3.3 Make a local model actually use it

Small local models need three things:

1. **A model with tool calling**: `qwen3` (4b/8b/14b), `qwen2.5` 7b+, `llama3.1` 8b,
   `mistral-nemo`. Very small models (≤3B) call tools unreliably.
2. **Function Calling = Native**: Workspace → Models → (model) → Advanced Params →
   *Function Calling: Native*. ("Default" mode works with any model but costs an extra LLM call
   per turn.)
3. **Enough context, small reads**: in Ollama the default context is small; set
   `num_ctx` ≥ 8192 (Advanced Params → *Context Length*). Keep the server capped
   (`--max-read-tokens 3000–4000`) so one `read_chunks` can't flood an 8k window.

Suggested **system prompt** for that model:

```text
You answer questions about AI-infra / Kubernetes projects
(KServe, llm-d, SGLang, agentgateway, Agent Router, Kubeflow, ...).
Always use the oss-docs tools instead of your memory:
1) search_docs with short keywords and the project id (list_projects if unsure);
2) read_chunks with only the 1–2 most relevant ids (max_tokens 1500);
3) answer briefly and cite the url and version you read. If the docs don't say it, say so.
```

### 3.4 Older Open WebUI (no native MCP): mcpo → OpenAPI

```bash
uvx mcpo --port 8766 -- uv --directory "$REPO" run oss-docs-mcp
```

Then **Settings → Tools → `+`** (OpenAPI tool server) → `http://host.docker.internal:8766`.
(8766 avoids clashing with rag-tutor's API on 8000.)

### 3.5 Quick checks

```bash
# endpoint alive (should print an initialize result with "oss-docs-mcp")
curl -s -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  http://localhost:8765/mcp \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"0"}}}'

# from inside the Open WebUI container
docker exec open-webui curl -s -o /dev/null -w '%{http_code}\n' http://host.docker.internal:8765/mcp   # 400 = reachable (plain GET is rejected by design)
```

| Symptom | Cause / fix |
|---|---|
| `421 Misdirected Request` / invalid Host | server bound to 127.0.0.1 → use `--host 0.0.0.0` |
| Connection refused from container | missing `host-gateway` mapping, or firewall on 8765 |
| Model never calls the tool | no tool-calling model, or Function Calling not *Native*; add the system prompt |
| Answer truncated / model forgets question | context too small → raise `num_ctx`, lower `--max-read-tokens` |
| Old docs | `uv run oss-docs sync` (the running server picks up the new DB on the next call) |

## 4. Other clients

- **Claude Desktop / Cursor / VS Code (Cline, Roo)**: same JSON as §1 in their MCP config file.
- **Goose**: `goose configure` → Add Extension → Command-line → `uv --directory $REPO run oss-docs-mcp`.
- **agentgateway (lab)**: add an MCP target `http://<host>:8765/mcp`; one route exposes it to
  every client with the gateway's auth.

## 5. rag-tutor (Quad-MCP)

`rag-tutor` (sibling directory) imports this index read-only and, in `/chat`, adds the top
version-pinned sections when the question **names an indexed project** (KServe, llm-d, SGLang,
agentgateway, Agent Router / Envoy AI Gateway, Kubeflow) — or when the request sets
`oss_docs_project` / `oss_docs_version`. `/mcp/status` and `/mcp/test` (`target: "oss-docs"`)
report it. Its `mcp_servers_config.json` also lists `oss-docs-mcp` for multi-MCP clients.
Requirement: `../oss-docs-mcp/data/oss_docs.db` exists (`oss-docs sync` or `oss-docs pull`).
