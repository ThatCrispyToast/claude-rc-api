# claude-rc-api

Unofficial Python client for Claude Code Remote Control, reverse-engineered from
the Claude Code CLI and exercised against the live API.

It comes as a [library](#library), a [CLI](#cli) and a [web UI](#web-ui), which
steer the Claude Code sessions running on your machines the way claude.ai/code
does. The library can also take the other side and
[host a session](#hosting-a-session) that claude.ai/code then steers. The
protocol is written up in [`API_REFERENCE.md`](./API_REFERENCE.md).

> [!IMPORTANT]
> **By default, Claude Code treats your messages as coming from another
> session.** Workers can hold these messages or read slash
> commands as ordinary text. To send your own input as a person, use the
> [optional browser workaround](#send-as-yourself). **It requires a separate
> claude.ai sign-in.** Only `claude-rc browser-login` opens a sign-in window.
> After login, sends run without a window. Peer delivery stays the default.

> [!WARNING]
> Unofficial and unsupported. The endpoints are private (`api.anthropic.com`),
> reconstructed from the CLI binary, and can change or break at any time. Use
> your own account, at your own risk.

> [!NOTE]
> A notable portion of this project is AI-generated. While the relevant code has been appropriately reviewed and tested, you should still operate at your own discretion.

## Install

```bash
pip install "claude-rc-api[cli] @ git+https://github.com/ThatCrispyToast/claude-rc-api"
```

The `cli` extra adds [rich](https://github.com/Textualize/rich) for a prettier
terminal; the library alone needs only [httpx](https://www.python-httpx.org).
With [uv](https://docs.astral.sh/uv/), `uv add` the same requirement, or run the
CLI without installing it:

```bash
uvx --from "claude-rc-api[cli] @ git+https://github.com/ThatCrispyToast/claude-rc-api" claude-rc list
```

## Getting started

1. Log in to Claude Code with a claude.ai account (Pro, Max, Team or
   Enterprise): run `claude`, then `/login`. API-key logins can't use Remote
   Control.
2. Start a session to drive: run `claude remote-control` (or
   `claude --remote-control`) in any project.
3. Check that the client sees it: `claude-rc list`.

The client finds that login on its own. [Credentials](#credentials) covers
where it looks and how to override it.

### Send as yourself

The Remote Control server identifies Claude Code's login as a peer even
when the message has `role: "user"`. The same request from a signed-in web
browser arrives as a person ([live comparison](./API_REFERENCE.md#23-anthropic-beta-matrix)).
Use this workaround for your own input. Keep automated messages on the default
client.

1. Keep your existing Claude Code login. Install the optional browser extra
   and Chromium in the same environment as the library.
   ```bash
   pip install "claude-rc-api[browser,cli] @ git+https://github.com/ThatCrispyToast/claude-rc-api"
   python -m playwright install chromium
   ```
2. Run **`claude-rc browser-login`** on a machine with a display. Sign in
   to claude.ai with the **same account and organization** in the dedicated
   Chromium window, then close that window. The command checks that the saved
   login can read the session list headlessly.
3. Opt in explicitly for each client or CLI invocation. Set `sid` to the
   session ID from `claude-rc list`.
   ```bash
   claude-rc send --as-user "$sid" "review the diff"
   claude-rc repl --as-user "$sid"
   claude-rc web --as-user    # prints the panel URL without opening a window
   ```

```python
from claude_rc import RemoteControlClient

with RemoteControlClient(as_user=True) as rc:
    rc.send_message(sid, "review the diff")
```

**No browser window opens on send, even if the login expires.** Each message
batch starts headless Chromium, posts to claude.ai and closes it. If sign-in
or browser verification is required, the send fails. Run `claude-rc browser-login`
again to renew access. There is no automatic retry as a peer. A network failure
can happen after the server accepted the message, so check the transcript
before resending.

The live check used Linux Chromium's headless Ozone backend with no display.
Other platforms use Chromium's standard headless mode. If the service asks for
verification on every headless launch, user delivery is unavailable there.

Only `user` events go through Chromium, including messages from
`send_and_collect` and the web panel. Send controls in separate batches.
Reads, controls and file transfers keep using Claude Code OAuth.

> [!WARNING]
> **The browser profile holds a separate signed-in session.** Protect
> `~/.config/claude-rc/browser` as you would your login. Signing out of
> Claude Code leaves the web login in place. Set `CLAUDE_RC_BROWSER_PROFILE`
> to use a different dedicated directory and `CLAUDE_RC_CHROMIUM` to use an
> installed Chromium executable. Use the same settings for login and sends.
> Only one process can use the profile at a time. Anyone with access to
> `claude-rc web --as-user` can send as you.

## CLI

```bash
claude-rc whoami                 # login, org and token status
claude-rc list                   # active sessions (--all adds archived, --pinned filters)
claude-rc get <id>               # session details, as JSON
claude-rc events <id>            # recent history
claude-rc watch <id>             # stream live, read-only
claude-rc info <id>              # summary, context, plan usage, git changes
claude-rc ask <id> "question"    # side question
claude-rc browser-login          # optional separate login for --as-user
claude-rc send <id> "message"    # send a message, print the reply (--file attaches one)
claude-rc output <id> <task>     # what a background command has printed so far
claude-rc repl <id>              # interactive chat
claude-rc rename <id> "title"    # retitle
claude-rc pin <id>               # pin in claude.ai/code's sidebar (unpin undoes it)
claude-rc web                    # browser control panel for all sessions
```

`<id>` is a session's `cse_…` id, as `list` prints it. `ask` is claude.ai's
"btw": the worker answers from its conversation without interrupting a running
turn or adding to the transcript (it costs a model call).

## Web UI

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/webui-dark.png">
  <img alt="The web UI: a sidebar of sessions beside one session's transcript, which ends in a Bash permission prompt with Allow and Deny buttons" src="docs/webui-light.png">
</picture>

A dependency-free browser control panel for your Remote Control sessions:

- **Sessions**: pins first, each with its effort, context use and status
  summary. Tick *archived* to include those.
- **Conversation**: watch the live event stream, send messages, ask side
  questions, allow or deny tool permissions.
- **Steering**: interrupt, model, permission mode, effort, pin, archive and
  unarchive.

```bash
claude-rc web                          # serves http://127.0.0.1:8765 and opens it
claude-rc web --port 9000 --no-open
```

It's a standard-library `http.server` (no new dependencies) that proxies the
`RemoteControlClient`. It speaks to the private API with *your* OAuth token and
does no auth of its own, so it binds to `127.0.0.1` by default. Pass
`--host 0.0.0.0` only if you accept that anyone who can reach it can steer your
sessions. On `127.0.0.1` it keeps out the other sites open in the same browser,
and so answers under no host name but `localhost`. Behind a proxy, pass the
proxy's name (`--allow-host box.example.net`) and have it leave the `Host` header
unchanged (nginx: `proxy_set_header Host $http_host`). With `--host 0.0.0.0`,
name the hosts too: without a list, any name will do, one that a hostile site
points at you included. You can also run it programmatically:

```python
from claude_rc import serve_webui

serve_webui(host="127.0.0.1", port=8765, open_browser=True)
```

## Library

```python
from claude_rc import RemoteControlClient

rc = RemoteControlClient()    # reads ~/.claude, refreshes the token as needed
sid = rc.sessions(statuses="active")[0]["id"]
```

Runnable scripts are in [`examples/`](./examples).

### Sessions

```python
# a page is the 20 newest, archived included, unless filtered
for s in rc.sessions(statuses="active"):
    meta = s.get("external_metadata") or {}
    print(s["id"], s["worker_status"], s["title"], meta.get("effort_level"))

rc.rename_session(sid, "release prep")
rc.pin_session(sid)             # claude.ai/code's Pinned group; unpin_session undoes it
rc.sessions(tags=PINNED_TAG)    # the pins (from claude_rc import PINNED_TAG)
rc.archive_session(sid)         # unarchive_session undoes it

# follow the session list instead of polling it
page = rc.list_sessions(statuses="active")
for kind, s in rc.watch_sessions(resume_token=page["resume_token"]):
    print(kind, s["id"], s["worker_status"], s["title"])    # kind: added | changed
```

The session object already carries the cheap answers, no round trip needed:
`external_metadata` has `effort_level`, `context_usage` (`used_tokens` /
`max_tokens`), `post_turn_summary` (a one-line `status_detail`, plus
`needs_action` when it waits on you) and the worker's `container_cc_version`,
and `tags` holds `ui:pinned` for a pinned session.

### Messages

```python
# ask and wait for the answer: sends, streams from the message on,
# and returns the turn's events once it ends
events = rc.send_and_collect(sid, "summarize the current diff", print_stream=True)

# observe read-only
for ev in rc.stream_events(sid):
    if ev.role == "assistant":
        print(ev.text())
    if ev.type == "result":
        break

# attach files: stored with your login, then fetched by the worker
stored = rc.upload_file("plot.png", open("plot.png", "rb").read())
rc.send_message(sid, "what is wrong with this plot?", attachments=[stored])
```

With the default Claude Code login, workers may hold messages, read slash
commands as text and return `False` from `cancel_queued_message` even while a
message is waiting. See [Send as yourself](#send-as-yourself) for the separate
login required by `RemoteControlClient(as_user=True)`.

Relaying a stream? `stream_events(sid, keepalives=True)` also yields the
server's heartbeat (every ~15 s) as a `keepalive` event: write your own, and
stop when your reader has gone.

### Prompts

```python
# answer the worker's prompts
for ev in rc.stream_events(sid):
    if ev.is_blocking_control and ev.control_subtype == "can_use_tool":
        req = ev.payload["request"]
        rc.respond_permission(sid, ev.request_id, allow=True,
                              tool_input=req["input"], tool_use_id=req.get("tool_use_id"))
        break
    if ev.settles_prompt:    # someone else answered it, or the worker withdrew it
        break
```

### Steering

```python
rc.interrupt(sid)
rc.set_model(sid, "claude-opus-5-6")
rc.set_permission_mode(sid, "acceptEdits")
rc.set_effort(sid, "high", wait=6.0)    # low|medium|high|xhigh|max, or None = auto
rc.set_fast_mode(sid, True)             # billed to usage credits; ControlRejected if it can't be had
```

### Worker queries

Each of these waits for the worker's verdict, and raises `ControlRejected` or
`ControlTimeout` when it doesn't get a good one.

```python
# "btw": no interruption, not in the transcript
rc.side_question(sid, "what are you stuck on?")

rc.get_context_usage(sid)         # {totalTokens, maxTokens, percentage, categories…}
rc.get_usage(sid)                 # plan limits: rate_limits.limits[{kind, percent, resets_at}]
rc.get_workspace_diff(sid)        # {stats: {filesCount, linesAdded, linesRemoved}, …} | None

# a background command, by the task_id of its system/task_started event
rc.get_task_output(sid, "b5rkopq8x")["output"]    # the last 8 KiB it printed
rc.stop_task(sid, "b5rkopq8x")

# any other control subtype (see API_REFERENCE.md §3.2)
rc.request_control(sid, "mcp_status")
rc.request_control(sid, "mcp_status", live=True)  # to whoever is watching, not logged
```

### Hosting a session

`RemoteControlWorker` holds a session's worker seat, the part the `claude`
process normally plays. The session is listed in your claude.ai/code and Claude
apps, what you send it there arrives here, and what this side writes is the
transcript they show. What answers is up to you: the server checks that the
worker holds the seat, not that it is Claude Code.

```python
import os
from claude_rc import (RemoteControlClient, RemoteControlWorker, worker_assistant,
                       worker_init, worker_initialize_response)

rc = RemoteControlClient()
session = rc.create_session("echo")    # listed at once, with no worker yet
# repository="owner/name", branch="main" files it under that repository in the app
init = worker_init(model="echo", cwd=os.getcwd())

with RemoteControlWorker(rc, session["id"]) as worker:    # claims the seat, heartbeats
    worker.send(init)
    for ev in worker.events():         # what controllers send, as it arrives
        if ev.type == "user":
            worker.begin_turn(ev)
            worker.send(worker_assistant(f"echo: {ev.text()}", model="echo"))
            worker.end_turn(ev)        # posts the `result` controllers wait for
        elif ev.control_subtype == "initialize":    # each controller sends it as it attaches
            worker.respond(ev, worker_initialize_response(model="echo"))
            worker.send(init)
        elif ev.type == "control_request":
            worker.reject(ev, f"not supported: {ev.control_subtype}")
```

That loop is the whole contract, and the app waits on each part of it: a
`system/init` at the start and after every `initialize`, a turn around every
user message, and an answer to every control request (a refusal is always
safe). [`examples/echo_worker.py`](./examples/echo_worker.py) runs it.

The rest of a Claude Code transcript is there to use:

```python
from claude_rc import worker_stream_event, worker_tool_result

# a tool call and its result: the app draws Bash, Write and Edit as it does Claude Code's
call = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}
worker.send(worker_assistant([call], model="echo"), worker_tool_result("t1", "README.md\n"))

# ask before acting: a permission card in the app, the session waiting on it
request_id = worker.request_permission("Bash", {"command": "rm -r build"},
                                       tool_use_id="t2", description="Run: rm -r build")
# ... the answer arrives through events() as a control_response naming request_id
# permission_suggestions=[...] adds "Always allow" to the card (API_REFERENCE.md §5.3)

# a file the app attached to a message: it arrives as a reference
for attached in ev.payload.get("file_attachments") or []:
    data = rc.download_file(attached["file_uuid"])    # attached["file_name"], ["is_image"]

# a file for the user: stored with the account's login, then named in the result of a
# SendUserFile call, which the app draws as a file card (API_REFERENCE.md §5.3)
stored = rc.upload_file("plot.png", data)
call = {"type": "tool_use", "id": "t3", "name": "SendUserFile", "input": {"files": ["/w/plot.png"]}}
sent = {"attachments": [{"path": "/w/plot.png", "size": len(data), "isImage": True, "file_uuid": stored["file_uuid"]}]}
worker.send(worker_assistant([call], model="echo"),
            worker_tool_result("t3", "1 file delivered", tool_use_result=sent))

# a reply as it is written, for whoever is watching
delta = {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hel"}}
worker.send(worker_stream_event(delta), ephemeral=True)

worker.report_metadata(model="echo", context_usage={"used_tokens": 1200, "max_tokens": 8000})
```

```python
from claude_rc import worker_conversation_reset, worker_shutting_down

# /clear: the app empties its transcript and the session carries on
worker.send(worker_conversation_reset(new_id, user_message_uuid=ev.id))

# leave as Claude Code does when it exits: the session is archived, not left "disconnected"
worker.send(worker_shutting_down())
worker.close(archive=True)             # rc.unarchive_session(sid) reopens it for a later worker
```

A session has one worker at a time. Claiming the seat evicts whoever held it,
whose calls then raise `WorkerEvicted`; so does archiving the session. Messages
sent while no worker was attached are delivered when one connects.
[API_REFERENCE.md §5](./API_REFERENCE.md#5-the-worker-side-hosting-a-session)
has the protocol, and what the app expects of a worker.

### Managed Agents

`ManagedAgentsClient` covers the sibling public Sessions API (`/v1/sessions`,
`x-api-key`), which runs agents in Anthropic's cloud instead of on your machine.

```python
from claude_rc import ManagedAgentsClient

ma = ManagedAgentsClient(api_key="sk-ant-...")
agent = ma.create_agent(
    name="A", model="claude-opus-5-6", tools=[{"type": "agent_toolset_20260401"}]
)
env = ma.create_environment(
    name="e", config={"type": "cloud", "networking": {"type": "unrestricted"}}
)
sess = ma.create_session(agent=agent["id"], environment_id=env["id"])

ma.send_message(sess["id"], "hello")
for ev in ma.stream_events(sess["id"]):
    if ev.type == "agent.message":
        print(ev.text())
    if ev.type == "session.status_idle":
        break
```

## Events

`Event` normalizes both wire formats. For Remote Control the important payload
types are `user`, `assistant`, `result` (turn complete), `control_request` /
`control_response` (steering, prompts, and their answers), and `system` (`init`,
`status`, task events).

| Helper | Meaning |
| --- | --- |
| `ev.type` | Payload type |
| `ev.role` | `"user"`, `"assistant"` or `None` |
| `ev.text()` | Concatenated text blocks (handles str or block-list content) |
| `ev.tool_uses()` | The `tool_use` content blocks |
| `ev.sequence_num` | Remote Control's ordering and resume cursor (int) |
| `ev.source` | `"client"` (a controller) or `"worker"` (Claude Code) |
| `ev.is_turn_end` | A `result` (Remote Control) or `session.status_idle` (Managed Agents) |
| `ev.is_blocking_control` | A worker prompt waiting on you (never a controller's own request) |
| `ev.settles_prompt` | That prompt is over: a controller answered it, or the worker withdrew it |
| `ev.request_id` | The id a `control_request` carries, a `control_response` answers, or a cancel withdraws |
| `ev.worker_state` | `{model, effort, permission_mode, claude_code_version, fast_mode}`, from a `system` `init` or `status` event |
| `ev.capabilities` | What the worker can do beyond the basics, from a `system` `init` event |
| `ev.attestation` | `"UNSPECIFIED"`, `"VERIFIED"`, `"ABSENT"`… (Trusted Devices) |

## How it works

Remote Control relays, it doesn't run cloud compute. Your local
`claude remote-control` process runs Claude and holds an outbound connection to
Anthropic; the web app and mobile app act as a controller that posts messages
and reads the session's event stream. This library plays that controller role.

```
your script ──► POST /v1/code/sessions/{id}/events           send a message
            ◄── GET  /v1/code/sessions/{id}/events/stream    read the reply (SSE)
```

By default requests carry the Claude Code OAuth bearer token and an
`x-organization-uuid` header when available. With `as_user=True`, message
POSTs use the browser's own session on `https://claude.ai`. The library
leaves the cookies in Chromium.

`RemoteControlWorker` plays the other role, the local process's. It creates a
session and claims its worker seat with the same OAuth token, and from then on
uses the seat's own short-lived token:

```
your worker ──► POST /v1/code/sessions, …/{id}/bridge        create a session, claim its seat
            ◄── GET  …/{id}/worker/events/stream             what controllers send (SSE)
            ──► POST …/{id}/worker/events                    the transcript
            ──► PUT  …/{id}/worker, POST …/worker/heartbeat  state, liveness
```

## Credentials

The client finds your login the way the CLI does, and an environment variable
overrides each part of it:

| | Read from | Override |
| --- | --- | --- |
| OAuth token | `~/.claude/.credentials.json`; on macOS, the login Keychain item `Claude Code-credentials` first | `CLAUDE_RC_ACCESS_TOKEN` or `CLAUDE_CODE_OAUTH_TOKEN` |
| Organization | `organizationUuid` in `~/.claude.json` | `CLAUDE_RC_ORG_UUID` |
| Trusted Devices token | `trustedDeviceToken`, next to the login that enrolled | `CLAUDE_TRUSTED_DEVICE_TOKEN` (the CLI's own) |

**Token refresh** writes the new tokens back where they came from (the
credentials file or the macOS Keychain item) the way the CLI's own refresh
does: only over the login it refreshed, keeping the rest of the document.
Neither that nor an enrollment takes the CLI's lock files, so a write racing one
of the CLI's can lose one side. `persist_refresh=False` keeps refreshes in
memory and turns lazy enrollment off, but the refresh token a refresh spends is
the CLI's too, so the CLI must sign in again.

**Trusted Devices.** Orgs that require them refuse an unenrolled machine with a
403 `untrusted_device`. The client then enrolls it as the CLI does
(`enroll_trusted_device`, which emails the account owner), saves the token, and
retries, with the CLI's guards against enrolling in a loop. Workers can still
drop controller events that carry no device signature; this library doesn't
sign. `ev.attestation` shows what the server recorded, and
[API_REFERENCE.md §3.4](./API_REFERENCE.md#34-device-attestation-trusted-devices)
has the details.

## Safety

- **Reading changes nothing.** `list`, `get`, `events`, `watch` and the
  `RemoteControlClient` read methods (`watch_sessions` included) are read-only.
- **Steering injects into a live session**, so only use `send`, `repl`,
  `send_message`, `interrupt` and the other steering calls on sessions you own.
  `rename`, `pin` and `archive` change what every controller's list shows.
- **Hosting adds a session to your account.** `create_session` lists a new
  session in your claude.ai/code and apps (yours only). Sessions can't be
  deleted, only archived. Claiming the seat of a session that has a worker
  (`RemoteControlWorker` on a live Claude Code session's id) evicts that worker.
- **Worker queries leave a trace.** `ask`, `info`, `side_question` and `get_*`
  leave a `control_request` / `control_response` pair in the event log, as
  claude.ai's own attach does (a live one, `get_task_output` included, only the
  request). A side question also costs a model call.
- **Your login can change on disk.** A token refresh rewrites the stored login,
  and a Trusted Devices enrollment emails the account owner; see
  [Credentials](#credentials).
- This project never prints or transmits your tokens.

## Development

```bash
uv sync --extra cli --extra test    # runtime, pretty CLI and pytest
uv run --extra test pytest -q       # offline: no network, no credentials
```

```
claude_rc/
  credentials.py   # OAuth load + refresh (file or macOS Keychain), org uuid
  client.py        # RemoteControlClient (mode A) + ManagedAgentsClient (mode B)
  browser.py       # optional interactive login and headless user messages
  worker.py        # RemoteControlWorker: the worker side of a session
  events.py        # Event model + builders for both wire formats, both sides
  sse.py           # dependency-free SSE parser
  cli.py           # `claude-rc` command line
  webui.py         # `claude-rc web`, the stdlib http.server control panel
  static/          # the web UI single-page app
API_REFERENCE.md   # full reverse-engineered protocol reference
docs/              # web UI screenshots, from made-up sessions by screenshot.py
examples/          # runnable examples
tests/             # offline unit tests (pytest)
```

### Used by

[`claude-remote-bridge`](https://github.com/ThatCrispyToast/g2-claude-remote)
(the `server/` half of the Claude Remote glasses app) depends on this package
straight from git and wraps `RemoteControlClient` in a JSON + SSE HTTP bridge.
It imports `client`, `credentials`, and `events` (prompt answers, side
questions, the session metadata) and resolves this repo's default branch on each
fresh `uv` install, so keep those three backwards-compatible.

## License

[MITNC-1.0](LICENSE) (MIT + NO CLAUDE). Outside contributions merged
before 2026-12-19 were made under the [MIT License](LICENSE-MIT), and that code
remains available under it.
