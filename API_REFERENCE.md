# Claude Remote Control API — Reverse-Engineered Reference

> **Unofficial.** Reconstructed from the Claude Code CLI (a Bun single-file
> executable) and the API docs it embeds. Its source was last read at 2.1.337
> for the controller side and 2.1.332 for the worker side. Releases from
> 2.1.339 on carry bytecode and no source, so what is said of them comes from
> the strings they hold and from watching a live 2.1.355 worker. These are private
> endpoints used by `claude.ai/code` and the Claude mobile apps. They are not a
> supported public interface and can change without notice. The list/read paths
> here were exercised against the live API; write/steer paths are documented from
> the client code. The worker side (§5) was exercised live with a worker that
> is not Claude Code.

---

## 1. The big picture

"Remote Control" lets `claude.ai/code` (web) and the Claude mobile app drive a
Claude Code session that is **running on your own machine**. The local `claude`
process registers as a **bridge** (a self-hosted, bring-your-own-compute
environment worker), keeps an outbound-only connection to Anthropic, and relays
its native event stream. The web/app is just a **controller** that sends messages
and reads the stream.

There are **two related HTTP surfaces**, both on `https://api.anthropic.com`:

| | **Remote Control** (mode A) | **Managed Agents** (mode B) |
|---|---|---|
| What runs Claude | **Your machine** (byoc) | Anthropic cloud |
| Session paths | `/v1/code/sessions/*` | `/v1/sessions/*` |
| Auth | claude.ai **OAuth Bearer** | **`x-api-key`** |
| `anthropic-beta` | `ccr-byoc-2025-07-29` | `managed-agents-2026-04-01` |
| Session id prefix | `cse_…` (alias `session_…`) | `sesn_…` |
| Event wire format | Claude Code **stream-json** (`user`/`assistant`/`result`/…) | dotted (`agent.message`/`session.status_idle`/…) |
| Send envelope | `{session_id, events:[{payload: <ev+uuid>}]}` | `{events:[<ev>]}` |
| Who creates the session | its worker: the local CLI (`claude remote-control`), or any program (§5) | you, via `POST /v1/sessions` |

**To act like the webpage** (what most of this project does) you use **mode A** as a
*controller*: `GET /v1/code/sessions` → `POST …/events` → `GET …/events/stream`.
**To act like the CLI**, hosting a session the webpage then steers, you use the
*worker* calls of §5.
`ccr` = **C**laude **C**ode **R**emote control; `byoc` = **b**ring-**y**our-**o**wn-**c**ompute.

---

## 2. Authentication

### 2.1 Mode A — Remote Control (OAuth)

Requires a **claude.ai OAuth login** (Pro/Max/Team/Enterprise). API keys are *not*
accepted for Remote Control. The CLI stores tokens after `/login`:

**`~/.claude/.credentials.json`**
```json
{
  "claudeAiOauth": {
    "accessToken":  "<108-char OAuth token>",
    "refreshToken": "<108-char token>",
    "expiresAt":     1784158110498,          // epoch ms
    "refreshTokenExpiresAt": 1786217343498,
    "scopes": ["user:inference","user:profile","user:sessions:claude_code", ...],
    "subscriptionType": "max",
    "clientId": "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
  }
}
```
The scope that gates Remote Control is **`user:sessions:claude_code`**.

On **macOS** the CLI keeps the same JSON document as the secret of a
login-Keychain generic password: service **`Claude Code-credentials`**,
account `$USER` (or `claude-code-user` when the name has characters outside
`[A-Za-z0-9._-]`). It reads the Keychain first and falls back to the file, and
when a Keychain write succeeds where no item existed, it deletes the file
(2.1.312). Its calls, which this library mirrors:
```
security find-generic-password -a <account> -w -s "Claude Code-credentials"   # exit 44 = no item
security -i <<< 'add-generic-password -U -a "<account>" -s "<service>" -X "<hex of the JSON>"'
```
The hex goes over `security -i`'s stdin so `ps` can't see it, except when the
command is longer than 4032 characters (an `mcpOAuth` block gets there): then
the CLI passes the same arguments on argv. An item that isn't valid JSON reads
as no item. The service name has two variants this library doesn't follow
(it reads only the default item and file): a config-dir suffix
`-<first 8 hex of sha256(dir)>`, taken from `CLAUDE_SECURESTORAGE_CONFIG_DIR`
when that is set at all (set but empty: no suffix) and otherwise from
`CLAUDE_CONFIG_DIR`, and `CLAUDE_CODE_CUSTOM_OAUTH_URL`, which makes it
`Claude Code-custom-oauth-credentials`. `load_credentials()` reads the Keychain
first on macOS (unless given an explicit path), and refreshes write back to
the same item.

**Saving a refresh** (2.1.312, both stores): the CLI takes
`~/.claude/.oauth_refresh.lock`, gives up if the store can't be read (no
token spent), adopts tokens another process already rotated, and saves with a
compare-and-swap: only while the stored `refreshToken` is still the one it
posted (or `""`). A store that a sign-in or sign-out has changed is left
alone. It keeps the block's other fields (`subscriptionType`, `rateLimitTier`,
…), and every store write holds `~/.claude/.storage-write.lock`.
`refreshTokenExpiresAt` is when the login as a whole ends (the CLI warns as it
nears), and a refresh never moves it later (2.1.322): the stored time stays, or
drops to the response's `refresh_token_expires_in` when that is sooner. A
stored value that isn't an epoch-ms time between 2025 and ten years ahead is
removed. This
library follows the same rules without the two locks, and a little stricter:
a Keychain it can't read stops the refresh (the CLI may still refresh from
its 30-second cache). `RemoteControlClient` adopts rotated tokens, and
`refresh_credentials()` checks the store before posting and saves after. If
that save fails, it returns the new tokens anyway (they are the only valid
pair), logs a warning, and sets `stale_refresh_token` to the spent token the
store still holds. Until a later refresh saves over it, the client doesn't
reload that stale pair, or the `""` the CLI clears it to.

**Organization UUID** (the `x-organization-uuid` header) lives in
**`~/.claude.json`** → `oauthAccount.organizationUuid` (a top-level
`organizationUuid` in `.credentials.json` is used as a fallback). `/v1/code/*`
answers without the header (list, get and events checked live 2026-11-10; the
CLI's get / update / archive calls send it only on the `/v1/sessions` compat
path), so a missing UUID is not fatal.

**Request headers** (builder `DC(token)` + `Gnd`/`l$g`):
```
Authorization:              Bearer <accessToken>
Content-Type:               application/json
anthropic-version:          2023-06-01                 # all these private paths need
anthropic-client-platform:  web_claude_ai              # compatibility with older workers, see §2.3
x-organization-uuid:        <organizationUuid>         # optional on /v1/code/*
anthropic-beta:             ccr-byoc-2025-07-29         # only on the CLI's /v1/sessions compat path; /v1/code/* needs none
X-Trusted-Device-Token:     <token>                    # only if org requires Trusted Devices
User-Agent:                 claude-code/2.1.207         # any value works
```

**Token refresh** — `POST https://platform.claude.com/v1/oauth/token`
(note: **platform.claude.com**, not api.anthropic.com):
```
Content-Type: application/json
anthropic-beta: oauth-2025-04-20
User-Agent: anthropic-sdk-typescript/0.94.0 userOAuthProvider

{ "grant_type": "refresh_token", "refresh_token": "<...>",
  "client_id": "9d1c250a-e61b-44d9-88ed-5944d1962f5e" }
```
Response is standard OAuth (`access_token`, `refresh_token`, `expires_in`, and
`refresh_token_expires_in` when the login has an end). Refresh when
`expiresAt <= now`. 2.1.322's own login refresh also sends `scope`
(space-separated) in that body. `client_id` overridable via `CLAUDE_CODE_OAUTH_CLIENT_ID`;
bare token via `CLAUDE_CODE_OAUTH_TOKEN`.

### 2.2 Mode B — Managed Agents (API key)
```
x-api-key:         <sk-ant-... API key>
anthropic-version: 2023-06-01
anthropic-beta:    managed-agents-2026-04-01
Content-Type:      application/json
```

### 2.3 `anthropic-beta` matrix
| beta | used for |
|---|---|
| `ccr-byoc-2025-07-29` | Mode A's `/v1/sessions` compat path (not `/v1/code/*`) |
| `managed-agents-2026-04-01` | Mode B endpoints |
| `oauth-2025-04-20` | OAuth token refresh |
| `files-api-2025-04-14` | `/v1/files` (both modes) |
| `oidc-federation-2026-04-01` | enterprise WIF/OIDC token exchange |

**Message origin.** The server assigns the sender class of a Remote Control
message. In one bridge session on 2026-12-22, all of these sent a `user` event
with `message.role: "user"`. The worker stream (§5.2) distinguished them.

| Sender | Envelope `sender_class` | Payload `client_platform` |
|---|---|---|
| This library with Claude Code OAuth, on either `api.anthropic.com` or `claude.ai` | `SENDER_CLASS_CLAUDE_CODE_TOKEN` | absent |
| Claude Code 2.1.355's own `claude -p --cloud` | `SENDER_CLASS_CLAUDE_CODE_TOKEN` | absent |
| `RemoteControlClient(as_user=True)` with a signed-in browser on `claude.ai` | `SENDER_CLASS_PERSON_APP` | `web_claude_ai` |

The library and browser both sent `anthropic-client-platform: web_claude_ai`.
The controller's history included the platform when present, but omitted
`sender_class`. An accepted POST only confirms ingestion.

**Optional user messages** (`RemoteControlClient(as_user=True)`). Run
`claude-rc browser-login` to sign in to claude.ai separately. Thereafter each
batch of `user` events goes to `https://claude.ai/v1/code/sessions/{id}/events`
from a headless Chromium page on that origin. The body and ack are the ones
in §3.2. Chromium supplies the web login. A browser failure never opens a
window or retries with OAuth. Other calls still use §2.1. See
[setup and profile storage](./README.md#send-as-yourself).

Claude Code 2.1.328 and 2.1.355 treated Claude Code OAuth messages as peer messages.
The latter answered and read attached files, but the controls over waiting
messages passed them by.
`cancel_async_message` answers `{cancelled: false}` and the message is read all
the same, `update_queued_message` answers `unsupported`, an `interrupt` with
`cancel_queued` leaves them waiting, and the turn's `result` carries no
`user_message_uuid`.

---

## 3. Remote Control API (mode A — the controller surface)

Base: `https://api.anthropic.com`. Calls use the Mode-A headers from §2.1
except for the optional browser sends in §2.3.
`{id}` is a `cse_…` session id. Everything marked *verified* was exercised live
against Claude Code **2.1.301** workers on 2026-10-16; the rest is read from the
binary. Rechecked against **2.1.322** on 2026-11-10 and **2.1.355** on
2026-12-22; what is new is dated, or gives its version, where it appears.

### 3.1 Sessions

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/v1/code/sessions` | List your sessions, newest first — `?limit`, `?cursor=<next_cursor>`, and the filters below |
| `GET` | `/v1/code/sessions/watch` | SSE stream of changes to that list (below) |
| `GET` | `/v1/code/sessions/{id}` | Get one — **wrapped**: `{"response_shape": {…session…}}` |
| `PUT` | `/v1/code/sessions/{id}` | Update `{"title"}` or `{"add_tags", "remove_tags"}` → `{"session": {…}}` (verified; the CLI's own title/colour sync) |
| `POST` | `/v1/code/sessions/{id}/archive` | Archive/end (empty body `{}`; **200 or 409** = success) |
| `POST` | `/v1/code/sessions/{id}/unarchive` | Back to `active` → `{"session": {…}}`; **409** `invalid_status_transition` when it wasn't archived (verified 2026-11-10). The CLI expects a 403 `untrusted_device` / `session_stale_relogin` here from orgs that want elevated auth |
| `POST` | `/v1/code/sessions/{id}/mark_read` | Clear `unread` → `{"unread": false}`; optional `{event_id}` (an event's UUID, what the CLI sends) names the last one read. A `sequence_num` field is ignored |
| `POST` | `/v1/code/sessions/{id}/client/presence` | Announce/clear a watching client |

There is **no DELETE** for code sessions — archive only. Session **creation** is the
worker's side of the API (`POST /v1/code/sessions`, §5.1). A list page is
`{"data": [...], "next_cursor": …, "resume_token": …}` with the sessions bare;
only the single-session `GET` wraps its object in `response_shape`, with or
without `anthropic-beta` (checked live 2026-10-28). `get_session()` and
`update_session()` return the session itself.

**List filters** (verified 2026-11-10). A page holds `limit` sessions: 20 by
default, 200 at most, archived ones included. Repeat a parameter to give several
values (a comma-joined value is read as one):

| Parameter | Keeps |
|---|---|
| `statuses` | sessions in that `status` (`active`, `archived`) |
| `tags` | sessions carrying **any** of the tags |
| `exclude_tags` | sessions without the tag |

Unknown parameters are ignored, so a misspelt filter returns the unfiltered list.

**Watching the list** (verified 2026-11-10; the CLI's bridge uses it to learn
when to poll for work). `GET /v1/code/sessions/watch` with
`Accept: text/event-stream` and `Last-Event-ID: <resume_token>`, the token a
list page returned (the CLI mints one with `?limit=1`, and adds
`?include_trigger_sessions=true&exclude_tags=-`). Without a token it answers
`400 resume_token required — call ListSessions first`. Frames:
- `sync` — the stream is caught up; its `id:` is a newer resume token. One
  arrives at connect, and the CLI redials a stream that goes 6–9 minutes
  without another.
- `added` / `changed` — data is the whole session object. `added` was the first
  frame for a session on a watch, whether the session was new or had just
  changed for the first time since the token; later changes came as `changed`.
- `:keepalive` comments about every 13 s. The CLI redials a stream silent for 45 s.

As the CLI reads the refusals: `410` means the token is too old to resume from
(list again), `404` that the account isn't offered the stream, and `429`
carries `retry-after`.

**Session object** (verified):
```json
{
  "id": "cse_019B9e41WcXsxvZmtvJK9SEB",
  "title": "Add audio transcript functionality",
  "status": "active",                 // active | archived
  "status_bucket": "working",         // working | completed | blocked (lags: stays "blocked" after the block clears)
  "worker_status": "running",         // idle | running | requires_action
  "connection_status": "connected",   // connected | connecting | disconnected
  "environment_kind": "bridge",       // Remote Control = "bridge"
  "config": { "model": "claude-opus-5-6", "origin": "claude_code_cli", "mcp_connector_ids": [], … },
  "created_at": "2026-10-16T15:25:49.307782Z",
  "last_event_at": "2026-10-16T15:53:22.309103Z",
  "updated_at": "2026-10-16T15:53:22.309103Z",
  "environment_id": "",               // empty for a bridge session
  "user_message_count": "0",
  "tags": ["remote-control-repl", "config:auto-create-pr:off", "ui:pinned"],  // "ui:pinned" = pinned in claude.ai/code
  "unread": true,
  "external_metadata": {
    "container_cc_version": "2.1.301",          // the worker's Claude Code version
    "model": "claude-opus-5-6",
    "effort_level": "max",                      // the worker's CURRENT effort
    "context_usage": { "used_tokens": 44935, "max_tokens": 1000000, "after_boundary": "<uuid>" },
    "post_turn_summary": {                      // a server-side one-liner per turn
      "status_category": "completed",           // completed | need_input | …
      "status_detail": "rag committed and pushed; answers via OpenRouter Haiku",
      "needs_action": "",                       // what it waits on you for, when it does
      "recent_action": "…"
    },
    "rate_limit_info": { "status": "allowed", "rateLimitType": "five_hour", "resetsAt": 1792180800, "isUsingOverage": false },
    "usage": { "input_tokens": 2466, "output_tokens": 145184, "cache_read_tokens": …, "cache_write_tokens": … },
    "flag_settings": { "effortLevel": "xhigh", "ultracode": false },  // server fold of every apply_flag_settings SENT — rejected ones too
    "current_branches": { "owner/repo": "main" }, "worktree_state": { … },
    "pending_action": { … }                     // while worker_status == requires_action
  },
  "participants": [], "relations": []
}
```
The single-session `GET` adds `security_tier` (`standard` | `elevated`),
`session_url` (its claude.ai page), `metadata`, `requires_action_details_list`
and `client_presence`: who is watching, as
`[{client_id, last_pulse_at, platform}]` (verified 2026-11-10). Since then the
object has also gained `status_line` (a string), `unavailable_actions` (what the
apps should not offer, e.g. `CONVERSATION_USER_ACTION_STAR_CONVERSATION`),
`foreground_active` and `config.effort_level` (seen 2026-12-22).

`requires_action` on `worker_status` means the agent is blocked on you (a
permission prompt or dialog); details live in `external_metadata.pending_action`.
Read the permission mode from the `system/init` / `system/status` events (§3.3):
`external_metadata.permission_mode` is only there once a controller has sent
`set_permission_mode`, as the server's record of that (seen 2026-12-22). Prefer
`effort_level` over `flag_settings` for the same reason (it keeps values the
worker refused, a `fastMode` included).

**`POST …/client/presence`** — body `{client_id, connected_at}` (ISO-8601) to
announce, or `{client_id, clear:true}` to leave. The web client pulses this, and
each pulse shows in the session's `client_presence`.

**Pinned sessions** carry the tag **`ui:pinned`** (verified 2026-11-10: adding
it through `PUT …/{id}` with `{"add_tags": ["ui:pinned"]}` moved a session into
claude.ai/code's *Pinned* group, and `remove_tags` took it back out). So
`?tags=ui:pinned` lists the pins, and `pin_session()` / `unpin_session()` set
them. Archived sessions keep the tag.

claude.ai also keeps a per-user settings document this library can't reach, since
it **refuses OAuth tokens** (`403 permission_error`, `error_code:
oauth_token_not_accepted`, on both `api.anthropic.com` and `claude.ai`, checked
2026-10-30): `GET` / `PUT /api/claude_code/organizations/{org}/user_settings`,
`{userId, version, lastModified, checksum, content: {entries}}`, written one key
at a time with `If-Match`. Its key `ccd/dframe-starred-code` held a `starredIds`
list of `session_…` ids that matched the pins on that date; other keys seen were
`ccd/dframe-starred-cowork-remote` and `ccd/dframe-store` (sidebar state). The
Claude Code CLI has no client for it (`/api/claude_code/settings` is org-managed
policy, not this).

### 3.2 Sending events (steering)

`POST /v1/code/sessions/{id}/events`
```json
{ "session_id": "cse_...",
  "events": [ { "payload": { /* stream-json message, gets a uuid if missing */ } } ] }
```
Each event is wrapped in `payload`, and the client adds a `uuid` if the payload
lacks one. The ack (verified) is
`{"results": [{"event_id", "sequence_num", "duplicate"}], "attestation_feedback": null}`
— `sequence_num` is the event's place in the log, a ready cursor for §3.3.
The CLI's own controller reads two refusals here: `409` with
`error.type: session_not_active`, and `413` (or a `400` naming
`remote_tool_result_too_large`) for an event too big to store.
There is also a separate outbound channel `POST …/{id}/teleport-events`
(screen-mirroring) — not needed for steering.

**Send a user message** — payload is Claude Code stream-json, **not** `user.message`:
```json
{ "type": "user", "uuid": "<optional: your handle for cancel_async_message>",
  "message": { "role": "user",
    "content": [ { "type": "text", "text": "run the tests" } ] } }
```
`content` accepts the full Messages-API block union: `text`,
`image` (`{source:{type:"base64",media_type,data}}`), `tool_result`. A message
sent while a turn runs waits in the worker's queue, and is usually folded into
that turn rather than starting the next (§3.3, `result`).

**Attach files** by reference, as claude.ai does: store each with
`POST /api/oauth/file_upload` (§5.2, `upload_file()`) and list them beside
`message` as `file_attachments: [{file_uuid, file_name, is_image, mime_type}]`.
The worker downloads them and gives them to Claude with the message: a text file
and a PNG were both read (verified 2026-12-22; `send_message(attachments=)`).

**Steer and query via `control_request`** — payload
`{type:"control_request", request_id, request:{subtype, ...}}`. The POST only
queues it: the worker's verdict arrives later as a `control_response`
(`response: {subtype: success|error, request_id, response?, error?, error_code?}`)
in the event log, with `source: "worker"`. An error may name its kind in
`error_code` (`workspace_diff_pending`, `invalid_mode`, `internal_error` …),
which `ControlRejected.error_code` carries. **The remote-control (REPL)
worker's dispatch table** (each verified live unless noted):

| `request.subtype` | fields | verdict `response` / notes |
|---|---|---|
| `initialize` | `supportedDialogKinds?` | `{claude_code_version, current_model, current_permission_mode, commands, agents, models, pid, inbound_read_receipts, …}`, with `pending_permission_requests` / `pending_user_dialog_requests` beside it. claude.ai sends it on every attach (often twice) and the worker answers each with a fresh `system/init`. |
| `interrupt` | `cancel_queued?`, `spare_background_tasks?` | stops the running turn (jumps the queue). claude.ai has been seen to send `cancel_queued: true`, to drop queued messages too (peer messages stay queued, §2.3). From the binary: `spare_background_tasks` leaves background agents running |
| `set_model` | `model` (`null`/`"default"` = default) | may post `system/informational` notices, and a success may carry `{model}` (2.1.322); `only_if_model_is_current` is refused over RC |
| `set_permission_mode` | `mode` (`default` \| `auto` \| `plan` \| `acceptEdits` \| `bypassPermissions`) | |
| `apply_flag_settings` | `settings: {effortLevel?, ultracode?}`, or `{fastMode}` alone — nothing else over RC | `effortLevel` ∈ `low` `medium` `high` `xhigh` `max`, `null` = auto; anything else → `"unrecognized effortLevel"`. **Session-scoped**: re-emits `system/init` with the new `effort`, persists nothing. This is how the CLI's `/effort` reaches a worker — there is no `set_effort` subtype. ⚠️ Refused by RC workers through at least 2.1.212 (`"REPL bridge does not handle…"`); `RemoteControlClient.set_effort()` falls back to the `/effort` slash command there. **`fastMode`** (boolean; 2.1.340 and later, capability `remote_control_fast_mode_v1`) is claude.ai's Fast mode switch, `set_fast_mode()`. It is refused beside another key, and with the reason when it can't be had (`"this session's model has no fast mode"`); `system/init` reports `fast_mode_state` (`on` \| `off` \| `cooldown`) and `fast_mode_disabled_reason`. |
| `set_max_thinking_tokens` | `max_thinking_tokens` (int \| null), `thinking_display?` | unverified |
| `side_question` | `question`, `history?: [{question, response, fallback_notice?}]` | `{response: string \| null, synthetic: bool}` — claude.ai's "btw": answered from the conversation without interrupting the turn or entering the transcript (one model call; ~2–3 s on Haiku). `null` = nothing to answer from (empty conversation); `synthetic: true` carries a canned "(No answer available…)". Progress posts as `system/control_request_progress`; 11-minute deadline; `control_cancel_request` ends it with error `"Side question cancelled"`. |
| `cancel_async_message` | `message_uuid` | `{cancelled: bool, message_uuid?}` — withdraws a controller's queued user message (its payload `uuid`); `false` once a turn picked it up, and for peer messages (§2.3) |
| `update_queued_message` | `message_uuid`, and `priority: now \| next \| later` or `before_message_uuid` | `{outcome: applied \| already \| too_late \| unsupported}` — moves a waiting message, `now` being claude.ai's Send now (2.1.346 and later, capability `update_queued_message_v1`). Peer messages returned `unsupported` (§2.3) |
| `stop_task` | `task_id` | `{}` — the task posts `task_updated` (`killed`) → `task_notification` (`stopped`); unknown ids are acked too |
| `background_tasks` | `tool_use_id?` | backgrounds the running foreground shell task (`{backgrounded}`), or all of them — unverified |
| `get_task_output` | `task_id`, `liveReply: true` | `{output, total_bytes, truncated, task_id}` — the end of what a shell or Monitor task has printed, 8 KiB at most, while it runs or after (its last line is then `[exited with code 0]`). An id it doesn't know reads as empty. Over RC it only answers live (below; without `liveReply`, error_code `unavailable_on_connection`), from 2.1.341, capability `get_task_output_live_reply_v1`. From the binary: given an *agent's* task id (`agent_messages_v1`), live replies carry that agent's messages instead, paged by `after` / `before` and kept coming with `follow` |
| `get_context_usage` | `detail?: summary \| full` | `{totalTokens, maxTokens, percentage, model, autoCompactThreshold, isAutoCompactEnabled, categories:[{name, tokens, kind}], gridRows, messageBreakdown, …}` |
| `get_usage` | `skip_behaviors?` | `{subscription_type, rate_limits:{limits:[{kind: session \| weekly_all \| weekly_scoped, percent, resets_at, severity, scope}], five_hour, seven_day, …}, session:{total_cost_usd, total_lines_added, …}}` |
| `get_workspace_diff` | — | `{diff: {stats:{filesCount, linesAdded, linesRemoved}, perFileStats:[{path, added, removed, isBinary, isUntracked, status: modified \| added \| deleted}], hunks:[{path, hunks:[{oldStart, oldLines, newStart, newLines, lines}]}], omitted:{exact, files}, restricted, skippedLarge, rootId, source:{kind: "working-tree"}} \| null}` — the working tree against its last commit; each of `lines` keeps its `+`, `-` or space. An untracked file is listed (`isUntracked`, `status: added`, counts 0) with no hunks. `null` outside git, where claude.ai also reads `noDiffReason` (`"no-repository"`); an 8 s budget, then error_code `workspace_diff_pending` |
| `mcp_status` | `liveReply?` | `{mcpServers: [{name, status}]}` |
| `rename_session` | `title` | renames the worker's *local* session only — the title controllers list is `PUT /v1/code/sessions/{id}` (§3.1) |
| `set_color` | `color` | unverified |
| `file_suggestions` / `read_file` | `query` / `path, max_bytes?, offset?, encoding?, anchor?, liveReply?` | `{suggestions:[{path}]}`: a fuzzy search of the working directory; `""` lists its top level and `"dir/"` that directory, folders marked by a trailing `/`. / `{absPath, contents, lossy, truncated?}`, `absPath` echoing the path asked for; a file it won't read is the error `read denied: <path>`. With an `offset` (bytes) the answer adds `offset, read_bytes, total_bytes, etag` (2.1.355). Both verified 2026-11-18 |
| `mcp_authenticate`, `mcp_oauth_callback_url`, `mcp_reconnect`, `mcp_set_servers` | | MCP management; claude.ai's `mcp_set_servers` (server-injected MCP) is refused on RC sessions |
| `fork_conversation` | | `{forked: false, reason: "requires_remote_control_server"}` on a plain RC worker |

Other subtypes Claude Code knows get `"REPL bridge does not handle
control_request subtype: …"` with error_code `unsupported_request`
(`list_directory`, `get_settings`, `list_permission_rules` and
`start_shell_task` among them): claude.ai's `rewind_conversation`
(`target_message_uuid`, `last_seen_user_message_uuid`) is one, seen refused by a
2.1.318 worker. A subtype nobody knows gets no answer at all (2.1.355), so it
ends in `ControlTimeout`, and `send_task_message`, behind the apps' message box
for a running subagent, was refused by the server itself: 400, reason
`task_message_not_accepted` (2026-12-22).
claude.ai also sends `end_session` with `reason: "archived"`; the logs hold no
verdict for it.
A process that is shutting down refuses everything but the read-only queries.
To withdraw an in-flight request, send `{type:"control_cancel_request", request_id}`.

**Live answers** (verified 2026-12-22). A request with `liveReply: true` is
answered on the event stream alone, as an `ephemeral_event` holding a
`control_response` marked `live_only: true`. It has no sequence number, is in no
history, and goes to whoever is attached at that moment, so attach first and
then send. A `control_only=1` stream leaves it out. Refusals are still stored.
`request_control(live=True)` does all that. `get_task_output`, `mcp_status` and
`read_file` take the field; `get_workspace_diff` refuses it from a terminal
session, and the rest ignore it.

**Capabilities.** `system/init` lists what a worker can do beyond the basics
(`Event.capabilities`). A 2.1.355 terminal session's: `agent_messages_v1`,
`app_worded_deny_v1`, `ask_user_question_unanswered_v1`, `autofix_pr_menu_v1`,
`get_task_output_live_reply_v1`, `inline_paste_blocks_tagged_v1`,
`notification_turn_card_v1`, `queued_notifications`, `quick_reply_v1`,
`read_file_live_reply_v1`, `remote_control_fast_mode_v1`,
`send_to_project_menu_v1`, `shows_messages_to_auto_mode_on_computer`,
`side_question_hooks_v1`, `third_party_notification_caution`,
`ultrareview_menu_v1`, `update_queued_message_v1`.

**Answering the worker's prompts.** A worker blocks its turn with a
`control_request` of its own (`source: "worker"`): `can_use_tool` (a tool
permission) or `request_user_dialog`. Answer with a `control_response`:
```json
{ "type": "control_response",
  "response": { "subtype": "success", "request_id": "<the prompt's>", "tool_use_id": "<optional>",
                "response": { "behavior": "allow", "updatedInput": { /* optional */ } } } }
```
or `{"behavior": "deny", "message": "…"}`. `updatedInput` is optional in the
2.1.301 schema (older workers expect it — echo the request's `input`).
**AskUserQuestion arrives as `can_use_tool`**, not a dialog: answer it with an
allow whose `updatedInput` is the tool's input plus
`answers: {<question text>: <label>}` (an empty map dismisses it; the tool
crashes if `questions` is missing). Several labels are one string, joined with
`", "`: the tool records that, and claude.ai was only seen to send strings.
claude.ai's own allow carries `toolUseID` and `tool_name` inside that decision,
next to `updatedInput`. Workers now also say how to draw a prompt:
`server_heading` and `server_rows` (`[{at: [<input key>], label, role?, says?}]`).

A prompt ends one of three ways, and a controller should watch for each: any
controller's answer echoes back as a `control_response` (`source: "client"`);
the worker withdraws it with a `control_cancel_request` naming the prompt's
`request_id` (`source: "worker"`: it was answered at the terminal, or the turn
moved on); or the turn's `result` arrives. `Event.settles_prompt` is true for
the first two.

**Slash commands as user messages** run only when the server stamps the message
as a person's (§2.3). A 2.1.355 worker gave `/context` sent with Claude Code
OAuth to Claude as words, which cost a model turn (verified 2026-12-22).
When the worker executes a **local command**, the result shows `num_turns: 0`
and there is no model call. The transcript gains the synthetic `<command-name>`
user events plus a synthetic assistant echo
of the command output. Semantics are exactly "typed at that terminal" — so
`/effort <level>` **persists that machine's default** for the model, unlike the
`apply_flag_settings` control.

### 3.3 Receiving events

**Envelope** (both transports, verified):
`{sequence_num, event_id, event_type, source, created_at, device_attestation_status, sent_by_account_id, payload}`.
`source` is `client` (a controller — claude.ai, the apps, this library) or
`worker` (Claude Code). A controller's events also carry the delivery timestamps
`received_at` / `processing_at` / `processed_at`. `sequence_num` arrives as a
**string** — coerce to int.

**Stream (SSE):** `GET /v1/code/sessions/{id}/events/stream?from_sequence_num=N`
- Replays every persisted event after `N` (**exclusive**; `0` replays the whole
  backlog), then follows live. Reconnect with **both** `?from_sequence_num=<last>`
  **and** a `Last-Event-ID: <last>` header and de-dupe by `sequence_num`.
- `&control_only=1` narrows it to the control protocol: the stored
  `control_request` and `control_response` events only (verified 2026-11-10),
  and so no live answers (§3.2).
- Frame kinds (`event:` line):
  - `client_event` — a persisted event; `id: <sequence_num>`, data = the envelope.
  - `ephemeral_event` — never persisted, no sequence number: `stream_event`
    deltas, `system/thinking_tokens` and live answers (§3.2).
  - `session_update` — `{connection_status, …}` changes.
  - `delivery_update` — `{event_id, status, timestamp}` for a controller's event:
    `DELIVERY_STATUS_RECEIVED` → `…_PROCESSING` (it left the queue for a turn)
    → `…_PROCESSED` (the turn ended).
  - `catch_up_truncated` — a history gap.
  - `security_update` — `{security_tier}`, e.g. `elevated` (2.1.322, from the
    binary).
- Comment lines (`:keepalive`) are heartbeats: one at connect, then about every
  15 s, on an archived session's stream too. The CLI redials a stream that has
  been silent for 45 s, and so does `stream_events()`. With `keepalives=True`
  it also yields each one as an event of type `keepalive`, which gives a caller
  relaying the stream a regular turn to check its own reader is still there.
- On a dial that is refused, `stream_events()` renews the login after a 401 and
  the device token after a 403 `untrusted_device` (§3.4), and waits out a 408, 429
  or 5xx, unless `retry-after` asks for more than 30 s. Any other status is the
  answer.
- ⚠️ Lines end at `\n` alone. The JSON holds characters such as U+2028 and U+0085
  as they are (verified 2026-12-22), and a reader that splits lines at those too,
  as httpx's `iter_lines()` and Python's `splitlines()` do, loses the event.

**Poll (history):** `GET /v1/code/sessions/{id}/events?limit=N&sort_order=desc&cursor=C`
- `sort_order=asc` starts at the session's **first** event, `desc` at its newest
  (the CLI fetches `desc`). `cursor` is a sequence number: `asc` returns the
  events after it, `desc` the events before it. **`from_sequence_num` is
  ignored here** (stream only).
- Returns `{data:[envelope, ...], next_cursor, resume_cursor}`.

**stream-json payload `type` values** (the RC event vocabulary):

| `payload.type` | meaning |
|---|---|
| `system` / `init` | the worker's live settings: `model`, `effort`, `permissionMode`, `claude_code_version`, `fast_mode_state`, `capabilities`, `terminal_slash_commands`, `cwd`, `tools[]`… Re-posted on every model / mode / effort change and every controller `initialize`, so the newest one is current. |
| `system` / `status` | `permissionMode` + `status` (e.g. `compacting`, or `null`) |
| `system` / `compact_boundary` | context was compacted |
| `system` / `task_started`, `task_updated`, `task_notification` | a shell/agent task's lifecycle: `task_id`, `task_type` (`local_bash` …), `description`, `is_backgrounded`, `tool_use_id`, and for a subagent's `owned_by_subagent`, `parent_task_id`; the notification carries `status` (`completed` \| `stopped` …) and `summary` |
| `system` / `background_tasks_changed` | `tasks: [{task_id, task_type, description, run_id}]` — the running background set |
| `system` / `control_request_progress` | a long control (side question) working: `request_id`, `status` |
| `system` / `informational` | a notice (`content`, `level`) |
| `system` / `vcs_state_changed` | the worker's repo moved: `cwd`, `kind` (`push` …) |
| `system` / `worker_shutting_down` | the Claude Code process is exiting (`reason: host_exit`); a `result` followed it in the logs |
| `user` | a user turn — `{message:{role:"user", content:[...]}}` (sends, echoes, tool results) |
| `assistant` | assistant turn — `{message:{role:"assistant", content:[text\|thinking\|tool_use...]}}` |
| `result` | **turn complete** — `{subtype: success\|error_max_turns\|error_during_execution, is_error, num_turns, duration_ms, total_cost_usd, usage, stop_reason, terminal_reason, user_message_uuid}`. `user_message_uuid`, when present, is the `uuid` of the user message that started the turn; a message sent mid-turn usually joins the running turn instead of getting a `result` of its own |
| `stream_event` | partial streaming (ephemeral) |
| `control_request` / `control_response` / `control_cancel_request` | the control protocol (§3.2), from either side — `source` says whose |
| `conversation_reset` | `/clear` and its kin (`trigger: clear` \| `plan_mode_exit` \| `fresh_session` \| `onboarding`, `new_conversation_id`, `user_message_uuid?`, `timestamp?`): the events before it are no longer the conversation, and claude.ai stops drawing them (§5.3) |
| `rate_limit_event`, `tool_progress`, `tool_use_summary`, `active_goal`, `auth_status`, `env_manager_log` | auxiliary UI/telemetry events |

A turn ends on a **`result`** event (not `session.status_idle` — that's mode B).

### 3.4 Device attestation (Trusted Devices)

Every envelope carries `device_attestation_status`: `UNSPECIFIED`, `ABSENT`,
`VERIFIED`, `VERIFIED_BY_GATE`, `VERIFIED_KEYLESS_DEVICE`, `INVALID`, `UNCHECKED`,
`SERVICE_VOUCHED`, `SERVER_AUTHORED`, `SERVER_REPLAYED`, `TRANSITIVELY_VOUCHED`
(prefixed `DEVICE_ATTESTATION_STATUS_` on the wire). 2.1.301 workers filter
inbound controller events on it, by a policy the server sends
(`{accept_level, accept_statuses}`, default level `VERIFIED`). Without an
enforcing policy they accept and log unverified events — every event seen on
this project's personal Max account (October 2026) was `UNSPECIFIED`, claude.ai's
own included. Under
enforcement, a worker **drops** unverified user messages, prompt answers and the
mutating controls (`set_model`, `set_permission_mode`, `interrupt`, `stop_task`,
`background_tasks`, `cancel_async_message`, `set_max_thinking_tokens`,
`rename_session`, `set_color`, `apply_flag_settings`, `side_question`, the MCP
controls), and posts an assistant notice: *"Remote Control ignored a message that
arrived without a valid device signature (attestation: ABSENT). Re-pair the
sending device in Trusted Devices."* This library does not sign (it does send
`X-Trusted-Device-Token` when the credentials store has one); the send ack's
`attestation_feedback` is where the server would say more. A signing client
(2.1.322, from the binary) posts each event as
`{"payload": {…}, "device_attestation": {…}}`.

**Enrollment** (2.1.312): `POST /api/auth/trusted_devices` on
`api.anthropic.com` with the OAuth bearer and
`{"display_name": "Claude Code on <host> · <platform>"}` returns
`{device_token, device_id}`, and emails the account owner. The token goes in
the credentials store's top-level `trustedDeviceToken` (the
`CLAUDE_TRUSTED_DEVICE_TOKEN` env var overrides it and stops enrollment, for
the CLI and this library alike) and rides requests as
`X-Trusted-Device-Token`. An org that requires Trusted Devices refuses an
unenrolled caller with
`403 {"error": {"resource": "untrusted_device", "sub_reason": …}}`. The CLI
enrolls at sign-in, and lazily on such a refusal from its session client:
only when the token itself was refused (no `sub_reason`, or
`bound_unattested`; `served_call_unsigned` wants a device signature instead),
at most once every 5 minutes per process, and not while the refused token is
one a refusal enrolled less than a day ago (it stamps
`trustedDeviceEnrolledAfterRefusalAtMs`). A token the store gained meanwhile
is retried first, and enrollment uses the login the store holds; a
server-side switch can also turn enrollment off. `RemoteControlClient` does
the same lazy enrollment, as `claude-rc-api on <host> · <platform>`, when its
credentials came from a store it may write to, except that it can't see that
switch. It first retries as the store's login if a sign-in replaced its own,
and saves the token only next to the login that enrolled.

---

## 4. Managed Agents API (mode B — cloud sessions)

Fully cloud-hosted. Auth = `x-api-key` + `managed-agents-2026-04-01`. The flow is
**create agent → create environment → create session → send/stream events**.
(The CLI's bundled SDK also appends `?beta=true` to these paths; the public curl
docs omit it — the header alone is sufficient.)

### 4.1 Endpoint map

**Agents** (`agent_…`; archive-only, no delete; each update makes a new version)
`GET|POST /v1/agents` · `GET|POST /v1/agents/{id}` · `POST /v1/agents/{id}/archive` · `GET /v1/agents/{id}/versions`

**Environments** (`env_…`; `config.type` = `cloud` | `self_hosted`)
`GET|POST /v1/environments` · `GET|POST|DELETE /v1/environments/{id}` · `POST /v1/environments/{id}/archive`
· self-hosted work queue: `GET /v1/environments/{id}/work/stats`, `POST /v1/environments/{id}/work/{work_id}/stop`

**Sessions** (`sesn_…`; both delete and archive)
`GET|POST /v1/sessions` · `GET|POST|DELETE /v1/sessions/{id}` · `POST /v1/sessions/{id}/archive`

**Events**
`GET|POST /v1/sessions/{id}/events` · `GET /v1/sessions/{id}/events/stream`
(opt into live text deltas with repeated `?event_deltas[]=agent.message|agent.thinking`)

**Threads** (per-subagent streams in multiagent sessions; `archive`-only)
`GET /v1/sessions/{id}/threads` · `GET /v1/sessions/{id}/threads/{tid}` ·
`POST /v1/sessions/{id}/threads/{tid}/archive` ·
`GET /v1/sessions/{id}/threads/{tid}/events` · `GET /v1/sessions/{id}/threads/{tid}/stream`

**Resources** (`sesrsc_…`; SDK method is `add`, delete-only)
`GET|POST /v1/sessions/{id}/resources` · `GET|POST|DELETE /v1/sessions/{id}/resources/{rid}`

**Files** (`file_…`; beta `files-api-2025-04-14`; delete-only)
`POST /v1/files` (multipart, `purpose=agent`) · `GET /v1/files[?scope_id={sesn}]` ·
`GET /v1/files/{id}` · `GET /v1/files/{id}/content` · `DELETE /v1/files/{id}`

**Vaults / Credentials** (`vlt_…`; secrets for MCP/env-vars, attached via `vault_ids`)
`…/v1/vaults`, `…/v1/vaults/{id}/credentials[/{cid}][/archive|/mcp_oauth_validate]`

**Memory Stores / Memories / Versions**, **Deployments** (`depl_…`, cron), **Skills** — see §4.4.

### 4.2 Key request bodies

**CreateAgent** — `model`/`system`/`tools`/`mcp_servers`/`skills` live **here**, not on the session:
```json
{ "name": "Coding Assistant", "model": "claude-opus-5-6",
  "system": "optional", "tools": [{"type": "agent_toolset_20260401"}],
  "mcp_servers": [{"type":"url","name":"github","url":"https://.../mcp/"}],
  "skills": [{"type":"anthropic","skill_id":"xlsx"}] }
```
Built-in toolset `agent_toolset_20260401` = bash/read/write/edit/glob/grep/web_fetch/web_search.

**CreateSession**:
```json
{ "agent": "agent_abc123",              // string | {type:"agent",id,version} | {type:"agent_with_overrides",...}
  "environment_id": "env_abc123",
  "title": "optional",
  "resources": [ {"type":"github_repository","url":"...","authorization_token":"ghp_...",
                  "mount_path":"/workspace/repo","checkout":{"type":"branch","name":"main"}} ],
  "vault_ids": ["vlt_abc123"] }
```

**SendEvents** — bare events, no `payload` wrapper:
```json
{ "events": [ { "type": "user.message", "content": [{"type":"text","text":"hi"}] } ] }
```

### 4.3 Event types (mode B, dotted)

**Outbound:** `user.message`, `user.interrupt` (bare `interrupt` also accepted),
`user.tool_confirmation` (`tool_use_id`, `result: allow|deny`, `deny_message?`),
`user.custom_tool_result` (`custom_tool_use_id`, `content`, `is_error`),
`user.tool_result` (self-hosted environments, where you run the agent toolset),
`user.define_outcome`, `system.message` (only some models take it).

**Inbound:** `session.status_running|idle|rescheduled|terminated`, `session.error`,
`session.updated`, `session.usage`, `session.deleted` (ends the stream);
`workflow_run.*` where dynamic workflows are on; `agent.message|thinking|tool_use|tool_result|mcp_tool_use|mcp_tool_result|custom_tool_use|thread_context_compacted`;
`span.model_request_start|end` (end carries `model_usage`), `span.outcome_evaluation_*`;
multiagent `session.thread_created`, `session.thread_status_*`, `agent.thread_message_sent|received`;
stream-only live previews `event_start`/`event_delta` (delta type `content_delta`).
Sent events are **echoed** on the stream (first `processed_at:null`, then timestamped).

- `session.status_idle` carries `stop_reason` — `type:"requires_action"` means it's
  blocked on you (respond to each of its `event_ids`), `budget_reached` that it
  waits for a larger budget; otherwise the turn is done. A call to confirm is one
  whose event has `evaluated_permission: "ask"`.
- **No SSE replay.** On reconnect, open the stream then fetch history
  (`GET …/events`) and de-dupe by event `id` (prefixed `sevt_`).

### 4.4 Errors, pagination, rate limits

**Errors** — standard Anthropic envelope, HTTP status + `error.type`:
```json
{ "type":"error", "error":{"type":"invalid_request_error","message":"..."},
  "request_id":"req_..." }
```
`400 invalid_request_error`, `401 authentication_error`, `403 permission_error`,
`404 not_found_error`, `409` (conflict → still `invalid_request_error`),
`413 request_too_large`, `429 rate_limit_error` (+`retry-after`),
`500 api_error`, `529 overloaded_error`.

**Pagination** — `page`/`next_page` cursor scheme (`limit`, `order`); response
`next_page` (null at end). Only `GET /v1/sessions` also returns `prev_page`
(backward pagination). Files/Batches use `after_id`/`before_id` + `has_more` instead.

**Rate limits** (per org): create ops 300 rpm, reads 1,200 rpm. `429` includes
`retry-after`.

**API version.** The public docs now use `anthropic-version: 2026-10-21`.
`ManagedAgentsClient` stays on `2023-06-01`, whose behaviour Anthropic keeps.

---

## 5. The worker side: hosting a session

A Remote Control session has one **worker**, the program that receives what
controllers send and writes the transcript they read. Normally that is the
local `claude` process. Nothing in the protocol requires it to be: the server
checks that a worker holds the session's seat, not what it is. Everything in
§5.1–5.3 was exercised live on 2026-11-18 with workers that are not Claude
Code (an echo loop, and a bridge to OpenAI's Codex), and checked in
claude.ai/code. `RemoteControlWorker` implements it. A session shows in the
account's own claude.ai/code and apps and nowhere else.

### 5.1 Creating a session and claiming its seat (OAuth)

Two calls with the account's OAuth bearer and the Mode-A headers of §2.1. No
environment or machine is registered, which is why a bridge session's
`environment_id` is `""`.

**`POST /v1/code/sessions`** — `create_session()`:
```json
{ "title": "my session", "bridge": {}, "tags": ["optional"],
  "config": { "cwd": "/path", "model": "optional" } }
```
→ `{"deduplicated": false, "session": {…}}`. The session is listed at once:
`status: active`, `connection_status: disconnected`, `worker_status:
WORKER_STATUS_UNSPECIFIED`, `environment_kind: bridge`, and `config.origin` set
to the request's `anthropic-client-platform`. The server adds its own
`config:*` tags to whatever `tags` the body gave. Tags are free-form
(`codex-thread:<uuid>` was accepted, and `?tags=` then finds the session), so a
worker can keep its own bookkeeping there. The CLI's own are
`remote-control-repl` (a session started in the terminal),
`remote-control-cli`, `remote-control-app`, `remote-control-sdk`. The CLI also
sends `session_grouping_id` (from the binary).

For a checkout of a GitHub repository the CLI adds the repository to `config`
(read back from a live session, 2026-11-18; `create_session(repository=,
branch=)` sends the same):
```json
"sources":  [{ "type": "git_repository", "url": "https://github.com/OWNER/NAME", "revision": "main" }],
"outcomes": [{ "type": "git_repository", "git_info": { "type": "github", "repo": "OWNER/NAME", "branches": [] } }]
```
A session made without them gets the server's tag `config:no-git-repo`.
claude.ai/code lists such a session under "Remote Control" rather than under
its repository, and never asks its worker for a workspace diff: the Changes
panel stays at "No changes to show".

**`POST /v1/code/sessions/{id}/bridge`** — `bridge_session()`: claim the worker
seat. Body `{}`, or `{"expected_epoch": N}` to claim only if the seat is still
at epoch `N`. →
```json
{ "worker_jwt": "<bearer for …/worker/*>", "expires_in": 46800,
  "api_base_url": "https://api.anthropic.com", "worker_epoch": "1" }
```
- **Every claim starts a new epoch** (`worker_epoch` + 1), a conditional one
  with the right `expected_epoch` included, and the session turns `connected`.
- From then on the server refuses every call made as an earlier epoch with
  **409** `{"error": {"type": "epoch_conflict", "reason": "superseded_by_worker",
  "expected_epoch": "3", "actual_epoch": "1"}}`. That is how a session has one
  worker at a time, and how a displaced worker finds out.
- A conditional claim with the wrong epoch gets the same 409. A worker renews
  its token with `expected_epoch` so that it can't take the seat back from a
  successor.
- The CLI sends `X-Trusted-Device-Token` here when it has one, and expects
  `403 untrusted_device` from an org that requires Trusted Devices (§3.4), or
  `session_security_tier_below_org_policy` (from the binary).

### 5.2 The worker API (worker token)

Base: `{api_base_url}/v1/code/sessions/{id}`, with `Authorization: Bearer
<worker_jwt>` and `anthropic-version`. **Every body carries `worker_epoch`.** A
409 on any of these means the seat is gone: `superseded_by_worker`, or
`session_not_active` once the session is archived.

| Method | Path | Body → answer |
|---|---|---|
| `PUT` | `/worker` | `{worker_status?, requires_action_details?, external_metadata?, connection_status?}` → `{}` — the worker's state (below) |
| `GET` | `/worker` | → `{"worker": {external_metadata, session_id, worker_epoch, worker_status}}` |
| `POST` | `/worker/heartbeat` | `{session_id}` → `{"heartbeat_interval_seconds": 20}` |
| `GET` | `/worker/events/stream` | SSE: what controllers send (below) |
| `POST` | `/worker/events` | `{events: [{payload, ephemeral?}]}` → `{results: [{event_id, sequence_num, duplicate}], has_subscribers}` |
| `POST` | `/worker/events/delivery` | `{updates: [{event_id, status}]}` → `{}` |

**State** (`PUT /worker`). `worker_status` is `idle`, `running` or
`requires_action`; the session object's `worker_status` and `status_bucket`
follow it. The first PUT of an epoch registers the worker. While
`requires_action`, `requires_action_details` is `{tool_name,
action_description, request_id, tool_use_id, display_tool_name?,
raw_command?}` and the CLI mirrors the prompt in
`external_metadata.pending_action` (the same plus `input`), clearing both to
`null` afterwards. `external_metadata` keys are merged into the session's
(`model`, `effort_level`, `permission_mode`, `context_usage: {used_tokens,
max_tokens}` …; `null` clears one). Claude Code also reports
`container_cc_version` (its own version), `current_branches` (`{"OWNER/NAME":
"main"}`), `worktree_state`
(per repository: `branch`, `head_sha`, `is_dirty`, `unpushed_count`,
`upstream_exists` …), `rate_limit_info`, `turn` and `user_switched_model`.
⚠️ claude.ai asks a worker for `get_workspace_diff` only once the session's
`container_cc_version` is known and is 2.1.198 or later: a worker that leaves
it out gets no diff panel. `{"connection_status": "disconnected"}` is
the goodbye: the session shows as disconnected at once, and **stays so for
that epoch** even if it reports state again. Coming back means claiming the
seat again.

**Leaving.** A worker that only stops leaves its session `active` and
`disconnected`, listed among the live ones until someone archives it. Claude
Code ends its own as it exits (read from 2.1.332): it posts
`system/worker_shutting_down` (`reason: "host_exit"`) and a `result`, reports
`idle`, says goodbye, and archives the session with the account's login
(`POST …/archive`, §3.1). `RemoteControlWorker.close(archive=True)` does the
last two, in that order, because **an archived session refuses its worker's
calls** (409 `session_not_active`): archived first, it takes no goodbye and
stays listed as `connected` (verified 2026-11-25). An archived session keeps
its tags and is found with `?statuses=archived`; `…/unarchive` makes it
`active` again, and a worker can then claim its seat as before. Tags can be
changed on a live session (`add_tags` / `remove_tags`, §3.1), so a worker's
bookkeeping there can follow what it serves.

**Heartbeat** every `heartbeat_interval_seconds`. The CLI adds
`supports_heartbeat_probe`, `current_interval_seconds` and `idle_seconds`, and
on exit `release_lease: true` (from the binary).

**Inbound** (`GET /worker/events/stream`, `Accept: text/event-stream`).
`?from_sequence_num=N` plus a `Last-Event-ID: N` header resume after `N`.
Frames are `client_event` (`id:` = the sequence number), with `:keepalive`
comments about every 15 s. The data is an envelope like a controller's (§3.3)
with `source: "client"` and `sender_class`: only what controllers wrote comes
down this stream, never the worker's own events.
- From the start (no `from_sequence_num`), the server sends **the events no
  worker has reported `processed`**, and none of the finished ones. A message
  sent while no worker was attached is delivered when one connects, and so
  are the `initialize` requests of a controller that opened the session
  meanwhile.
- What arrives: `user` messages (the payload gains `server_received_wall_ms`,
  `trace_context`, sometimes `client_platform` (§2.3), and `file_attachments` when
  files were attached: below); `control_request`s (§3.2's
  table is what Claude Code serves; a worker answers what it can and refuses
  the rest); the `control_response` that answers one of the worker's own
  prompts, which claude.ai sends twice; and `control_cancel_request`.
- **Attached files come by reference.** A `user` event from claude.ai lists
  them beside its `message`: `file_attachments: [{file_uuid, file_name,
  is_image, mime_type}]`. The worker fetches each with the account's OAuth
  login, not the worker token: `GET /api/oauth/files/{file_uuid}/content` →
  the bytes, `application/octet-stream` (`download_file()`; answered on both
  `api.anthropic.com` and `claude.ai`, 404 `not_found_error` for an unknown
  id). Claude Code saves them and names their paths in the prompt.
- claude.ai sends on every attach: `initialize` (two or three times),
  `get_context_usage`, `mcp_set_servers`, and `get_workspace_diff` (again
  after each turn; see `container_cc_version` above). Its
  mode menu sends `set_permission_mode` with `auto`, `default` ("Manual"),
  `acceptEdits` or `plan`; its model menu sends `set_model` with a Claude
  model id.

**Delivery** (`POST /worker/events/delivery`): `status` is `received`,
`processing` (a turn took the message) or `processed`. Controllers see these as
`delivery_update` frames, and `processed` is what stops redelivery. The CLI can
also fold `delivery_updates` into an events upload.

**Outbound** (`POST /worker/events`): each row is `{"payload": <stream-json
event with a uuid>}`, plus `"ephemeral": true` for events that are shown to
whoever is watching and not stored (`stream_event` deltas). An event is stored
once per `uuid` (`duplicate: true` on a repeat), so an upload is safe to
retry. `has_subscribers` says whether any controller has the session open.
The CLI also marks replayed history with `"historical": true`, which the
server accepts with no visible difference, and mirrors its transcript to
`POST /worker/internal-events` for its own resume (from the binary).

**A file for the user** (verified 2026-11-25) is stored first, with the
account's OAuth login, not the worker token: `POST /api/oauth/file_upload`, a
`multipart/form-data` body with one part, `file` (its `filename` and
`Content-Type`), answers **201** `{file_uuid, file_name, file_kind,
size_bytes, media_type, created_at, …}`. `file_kind` is `image` for what the
app shows as a picture and `blob` for anything else. Only PNG, JPEG, GIF and
WebP are taken as pictures: an SVG sent as `image/svg+xml` is refused (400,
`image_processing_failed`), and sent as `application/octet-stream` it is a
`blob` (verified 2026-12-01). `upload_file()` does it, sending any other
picture as a plain file,
and `download_file()` reads the same bytes back. The `file_uuid` then goes in
the transcript, in the result of a `SendUserFile` call (§5.3), which is all
Claude Code's tool of that name is. From the binary, not exercised: a file
too large is a 413 whose `error.details.max_bytes` names the limit, which is
never under 30 MiB, and an account has an allowance of files to upload.

**Token.** `worker_jwt` lasts `expires_in` seconds (13 hours). The CLI renews
by claiming again with `expected_epoch`. `RemoteControlWorker` does the same
shortly before the token ends or on a 401, then reports its state under the
new epoch and redials the event stream; the session stays `connected`
throughout.

### 5.3 What claude.ai/code expects of a worker

Checked in the web app with a non-Claude worker. Each is something the app
waits on or draws from.

- **`system/init`** on attaching, after each `initialize`, and when the model,
  mode or effort changes: `model`, `cwd`, `permissionMode`,
  `claude_code_version`, `tools`, `slash_commands` … (§3.3). The mode label
  comes from `permissionMode`.
- **An answer to every `control_request`.** `initialize` wants
  `{claude_code_version, current_model, current_permission_mode, commands,
  agents, models, account, output_style, available_output_styles}`, with
  `pending_permission_requests` (the worker's open `can_use_tool` requests,
  whole) and `pending_user_dialog_requests` beside it. A refusal is always
  safe: the app shows a toast ("Model change couldn't be applied", "Couldn't
  switch to Auto. Still using Accept edits").
- ⚠️ **`get_context_usage` must be refused or answered in full.** A success
  with only some of Claude Code's keys (§3.2) breaks the session page
  ("Something went wrong loading this session"). With `totalTokens`,
  `maxTokens`, `rawMaxTokens`, `percentage`, `model`, `categories`, `gridRows`,
  `agents`, `mcpTools`, `memoryFiles`, `skills`, `slashCommands`,
  `messageBreakdown`, `apiUsage`, `autoCompactThreshold` and
  `isAutoCompactEnabled` present (empty lists are fine), the context meter
  works.
- **A turn** is: delivery `processing` and state `running`, the transcript
  events, a **`result`**, delivery `processed`, state `idle`. Without the
  `result` the turn never ends for a controller. An interrupted turn's
  `result` carries `terminal_reason: "aborted_streaming"`.
- **The transcript** is `assistant` events (text, `thinking`, `tool_use`
  blocks) and `user` events carrying `tool_result`. A `tool_use` named after
  one of Claude Code's tools is drawn as that tool: `Bash {command}` as "Ran
  a command", `Write {file_path, content}` and `Edit {file_path, old_string,
  new_string}` as a file card with its diff (and an entry under Outputs). A
  worker's `user` event with text content shows as a message the user typed
  at the terminal.
- **A file sent to the user** is a `tool_use` named `SendUserFile` (`{files:
  [path, …], caption?}`) and its `tool_result`, whose `user` event carries
  the tool's structured output beside its `message`: `tool_use_result:
  {caption?, attachments: [{path, size, isImage, media_type?, file_uuid}]}`,
  each `file_uuid` an upload's (§5.2; `worker_tool_result(…,
  tool_use_result=…)`). The app writes the caption and draws a card for each
  file, a picture as its thumbnail and any other by its name and size, each
  with a download button, and lists them under Outputs. A picture opens from
  the upload. Any other file opens in the file viewer, which asks the worker
  for it by its `path` (`read_file`): one the worker won't read shows "Can't
  read this file" there and still downloads. A call whose result is an error
  reads "Sending file Failed" (verified 2026-11-25).
- **A reply as it is written**: ephemeral `stream_event`s (`message_start`,
  `content_block_start`, `content_block_delta` with a `text_delta`,
  `content_block_stop`), then the stored `assistant` event with the same
  message `id`, then `message_delta` and `message_stop`.
- **A permission prompt** is a `can_use_tool` `control_request` from the worker
  (`tool_name`, `display_name`, `input`, `tool_use_id`, `description`) with the
  state `requires_action`. The app draws a card ("Allow Claude to write
  hello.txt?", the input as a diff, *Deny* / *Allow once*) and flags the
  session in its list. The answer is a `control_response` whose inner
  `response` is `{behavior: "allow" | "deny", …}` (§3.2). The worker takes a
  prompt down with a `control_cancel_request` naming it.
- **"Always allow"** appears on a permission card whose request carries
  `permission_suggestions`, e.g. `[{"type": "addRules", "rules": [{"toolName":
  "Bash", "ruleContent": "npm test"}], "behavior": "allow", "destination":
  "session"}]`. It becomes the card's main button, with *Allow once* in a
  menu beside it, under the line "“Always allow” lasts for this session and
  covers: Bash(npm test)", whatever `destination` says. An answer that took it
  carries the rules back as `updatedPermissions`; *Allow once* carries none.
- **Slash commands.** The app's `/` menu is its own list (`/btw`, `/model`,
  `/effort`, `/status`, `/usage`, `/diff`, `/compact` …) plus the worker's
  `slash_commands` from `system/init`, those shown as "Custom command". Many
  it runs itself and never sends as text: `/status`, `/usage`, `/config`,
  `/help`, `/diff`; `/tasks` (opens its Background tasks panel), `/mcp`
  (opens its own settings), `/permissions` (opens its mode menu), `/plan`
  (`set_permission_mode`) and `/rename <title>` (retitles the session, then
  `rename_session`). `/model <id>` arrives as `set_model` with whatever id
  was typed, and the app was seen to send that `set_model` again before the
  next message. Others arrive as `user` messages holding the command's text
  (`/effort`, `/compact`, `/sandbox`, `/clear`, `/exit`, and any it does not
  know), for the worker to run as Claude Code would. `/fast` is the app's
  own, but only for a worker that lists `fast` in its `slash_commands`:
  then the menu offers `/fast [on|off]` ("Turn fast mode on or off") and
  what is typed arrives as text (`/fast`, `/fast off`). For a worker that
  does not list it the app answers "/fast isn't a command here." and sends
  nothing. The worker reports the mode as `fast_mode_state` in
  `system/init`, for which the web app draws nothing (verified 2026-11-25).
- **`/clear`** arrives as that text. The transcript is emptied by a
  **`conversation_reset`** event from the worker (`new_conversation_id`,
  `trigger: "clear"`, `user_message_uuid` naming the `/clear` message,
  `timestamp`; `worker_conversation_reset()`): the app shows "No messages
  yet", and a session opened later shows only what came after the event.
  The session, its title and its worker carry on (verified 2026-11-25).
- **An archived session** reads "This session is archived" in place of the
  message box, with an Unarchive button, as soon as it is archived. That is
  how a worker's `/exit` shows: the answer, then the session ended (see
  Leaving, §5.2). `system/worker_shutting_down` draws nothing in the web app.
- **Its panels are the worker's answers.** `@` in the message box and the
  Files panel send `file_suggestions` (`""`, then what is typed, or `"dir/"`
  for a folder), a file opened there sends `read_file`, the Changes panel
  shows `get_workspace_diff`, and `/btw` opens a Side chat that sends
  `side_question` and shows its `response`.
- **A compaction** shows as "Compacted session" where a
  `system/compact_boundary` event sits (`compact_metadata: {trigger: auto |
  manual, pre_tokens?, post_tokens?}`); Claude Code brackets it with
  `system/status` events, `{status: "compacting"}` then `{status: null}`.
- **The model label** reads "Unsupported model" for a model id the app doesn't
  know, and its menu offers Claude models only.
- **The title** is the session's (`PUT /v1/code/sessions/{id}`, §3.1), which
  the worker's login may change at any time.

### 5.4 The older environment flow (from the binary, not exercised)

`claude remote-control` in server mode advertises a *machine*, on which the
app can then start sessions:

1. **Register:** `POST /v1/environments/bridge`
   `{machine_name, directory, branch, git_repo_url, max_sessions, metadata:{worker_type:"claude_code"}}` → `{environment_id}`.
2. **Long-poll for work:** `GET /v1/environments/{env}/work/poll` → work items
   `{id, secret(base64url JSON {version:1, session_ingress_token}), data:{type:"session", id:"cse_..."}}`.
3. **Per-session worker:** `POST /v1/code/sessions/{id}/worker/register`
   (Bearer = `session_ingress_token`) → `{worker_epoch}`, then the worker API
   of §5.2.

Bootstrap of Remote Control inside a running CLI is a **local control-RPC**
(`this.request({subtype:"remote_control", enabled, name})`), not an HTTP call.
Relevant env vars: `CLAUDE_BRIDGE_SESSION_INGRESS_URL`, `CLAUDE_BRIDGE_REATTACH_SESSION`,
`CLAUDE_BRIDGE_OAUTH_TOKEN`, `CLAUDE_BRIDGE_BASE_URL`, `CLAUDE_CODE_REMOTE_SESSION_ID`,
`CLAUDE_CODE_REMOTE_SEND_KEEPALIVES`.

---

## 6. Practical recipe: steer a live session like the webpage

```python
from claude_rc import RemoteControlClient

rc = RemoteControlClient()                       # reads ~/.claude credentials
sid = rc.sessions()[0]["id"]                     # a live `claude remote-control` session

# ask + wait for the answer (sends, then streams from the message on, stops on `result`)
for ev in rc.send_and_collect(sid, "summarize the diff", print_stream=True):
    pass

# or observe read-only
for ev in rc.stream_events(sid):
    if ev.role == "assistant":
        print(ev.text())
```

**Ordering rule:** resume from your own message. Mode A is server-side
resumable, so connecting after the send with `from_sequence_num` one below the
`sequence_num` its ack gives replays the gap as one buffered batch rather than
losing it (this is exactly what `send_and_collect` does). A point read *before*
the send can still have a running turn's `result` after it. Mode B has **no replay** (§4.3) — open the stream first
and reconcile against `GET …/events`, de-duping by event `id`. In both modes user
events queue server-side and process in order; `interrupt` jumps the queue.
