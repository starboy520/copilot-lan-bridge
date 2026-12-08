# Copilot LAN Bridge

Cross-platform Python gateway that lets Codex clients use GitHub Copilot models through an OpenAI Responses-compatible API.

- OpenAI-compatible `GET /v1/models` and `POST /v1/responses`
- Native Codex model discovery through `GET /v1/codex/models`
- Native Responses passthrough and Chat Completions adaptation, including Gemini
- Streaming SSE, text/image inputs, function calls, and custom tools
- OpenCode GitHub Copilot OAuth credentials
- Bearer authentication for LAN clients
- Windows, WSL, macOS, and Linux support

Clients continue to use `/v1/responses`. The bridge prefers native `/responses` support and otherwise converts requests and replies through Copilot's `/chat/completions` endpoint. Chat adaptation requires full conversation history in `input`; `previous_response_id` and other server-side conversation state are unsupported. Custom tools are wrapped as functions with a string `input` argument. Image generation tools are omitted. Codex's default hosted web search declarations are also omitted, and the model is told that hosted search is unavailable. Explicit search tool selection, other hosted tools, and unsupported input types return an error. Models that support only Anthropic Messages remain unavailable.

The bridge imposes no local HTTP request body size limit (`client_max_size=0`). Because GitHub Copilot's upstream `/chat/completions` endpoint enforces a 5 MiB request body cap, oversized adapted Chat Completions requests automatically re-encode inline base64 images (and omit the oldest historical images if still over budget) to stay within the upstream limit.

Recent Codex versions can fetch their model catalog directly from the bridge. Add `model_catalog_url` to your existing provider table, keeping its authentication settings:

```toml
[model_providers.copilot_lan]
name = "Copilot LAN Bridge"
base_url = "http://192.168.1.20:18787/v1"
model_catalog_url = "http://192.168.1.20:18787/v1/codex/models"
wire_api = "responses"
```

Remove any top-level `model_catalog_json` override and restart Codex. The URL uses the same Bridge API key as other endpoints. No export command, shell hook, or timer is needed on clients. New models are discovered when Codex fetches the catalog; an already-open menu is subject to Codex's own refresh and caching behavior (in VS Code, run `Developer: Reload Window` if a newly added model is not shown yet, or select it directly with `codex -m <model>`). This has been verified with Codex CLI 0.169.1 and 0.171.0.

When switching an existing Remote setup from a local catalog, reopening the IDE window can reconnect to the same long-running app-server, which retains its startup model catalog. Configuration hot reload does not replace that catalog. After current tasks finish, run `codex app-server daemon restart` on the remote host, then reconnect the IDE. Restarting the shared daemon interrupts its running tasks.

The **bridge host** needs a Codex CLI on its service's `PATH` that supports `codex debug models --bundled`. The bridge loads bundled capability metadata once per process, then builds each catalog from the current upstream model list (cached for 30 seconds). Bundled metadata is a template, not a model allowlist. Restart the bridge after upgrading its Codex CLI to reload metadata.

For older clients without `model_catalog_url`, manual export remains available. On the client, use the Python environment where this package is installed and ensure Codex CLI is on `PATH`:

```bash
python -m copilot_lan_bridge.codex_catalog \
  --base-url http://192.168.1.20:18787/v1 \
  --api-key-file ~/.config/copilot-lan-bridge/api-key \
  --output ~/.codex/copilot-models.json
```

For this legacy method, set `model_catalog_json = "/home/your-user/.codex/copilot-models.json"` at the top level of `~/.codex/config.toml`, before any table headers, using the output file's absolute path. Restart Codex. Re-export and restart to refresh a manually exported menu.

[完整中文安装与部署文档](README.zh-CN.md)

> Keep `auth.json`, bridge API keys, `.env` files, and logs out of Git. Use this gateway only in accordance with your GitHub Copilot plan and applicable terms.
