# claude-rc-api

Unofficial Python client for Claude Code Remote Control. Steer sessions on your
machines from [Python](#library), the [CLI](#cli) or the [web UI](#web-ui).
You can also [host a session](#hosting-a-session) for the Claude app.

> [!IMPORTANT]
> **By default, Claude Code treats messages as coming from another session.**
> It may hold them or read slash commands as text. [Sending as yourself](#send-as-yourself)
> requires a separate claude.ai login. Only sign-in opens a window.

## Install

```bash
pip install "claude-rc-api[cli] @ git+https://github.com/ThatCrispyToast/claude-rc-api"
```

Omit `[cli]` for the library alone (`httpx` only). To send as yourself,
replace `[cli]` with `[browser,cli]`.

## Getting started

Sign in to Claude Code with `/login` and your claude.ai account.
Run `claude remote-control` in your project, then open another terminal.
The client reuses your [Claude Code login](#credentials).

## CLI

```bash
claude-rc list                           # active sessions
sid=cse_...                              # replace with your session ID
claude-rc watch "$sid"                   # stream events until Ctrl-C
claude-rc send "$sid" "Review the diff"  # add --file PATH to attach a file
claude-rc repl "$sid"                    # interactive chat
claude-rc info "$sid"                    # context, usage and git changes
claude-rc ask "$sid" "What's left?"
claude-rc --help                         # all commands
```

`ask` uses a model call without interrupting the current turn or adding
the answer to the transcript. Only steer sessions you own.

### Send as yourself

With the `browser` extra installed, run these commands on a machine with a display.

```bash
python -m playwright install chromium
claude-rc browser-login
```

Sign in with the same account and organization, then close the dedicated
Chromium window. The command checks headless access. Opt in with
`RemoteControlClient(as_user=True)` or `--as-user` on `send`, `repl` or `web`.

```bash
claude-rc send --as-user "$sid" "Review the diff"
```

**Sends run without a window and never fall back to peer delivery.** If the
login expires, rerun `claude-rc browser-login`. Reads, controls and file
transfers still use Claude Code OAuth. Keep automated messages in [peer
mode](./API_REFERENCE.md#23-anthropic-beta-matrix).

Protect `~/.config/claude-rc/browser`. It stays signed in when you log out of
Claude Code. Only one process can use it at a time. To override the profile
or Chromium executable, set `CLAUDE_RC_BROWSER_PROFILE` or `CLAUDE_RC_CHROMIUM`
for both login and sends.

## Library

```python
from claude_rc import RemoteControlClient

with RemoteControlClient() as rc:
    for session in rc.sessions(statuses="active"):
        print(session["id"], session["title"])

    sid = input("Session ID: ")
    rc.send_and_collect(sid, "Summarize the diff", print_stream=True)
```

Use `send_message` to return immediately after the server accepts a message.
`send_and_collect` waits for the next turn to end or a prompt to block it.

| Task | Methods | Example or reference |
| --- | --- | --- |
| List and follow sessions | `sessions`, `watch_sessions` | [Sessions](./API_REFERENCE.md#31-sessions) |
| Read a transcript | `list_events`, `stream_events` | [Live stream](./examples/list_and_watch.py) |
| Send text or files | `send_message`, `send_and_collect`, `upload_file` | [Send and wait](./examples/send_message.py) |
| Answer prompts | `respond_permission`, `answer_question` | [Prompts and controls](./API_REFERENCE.md#32-sending-events-steering) |
| Steer a worker | `interrupt`, `set_model`, `set_effort`, `set_permission_mode` | [Client methods](./claude_rc/client.py) |

### Hosting a session

`RemoteControlWorker` lets your program answer messages from the Claude app.
Run `python examples/echo_worker.py` to try the [echo bot](./examples/echo_worker.py).

Each session has [one worker](./API_REFERENCE.md#5-the-worker-side-hosting-a-session).
Attaching another evicts it. You can archive a test session but can't delete it.

### Managed Agents

For cloud sessions, use `ManagedAgentsClient` with an Anthropic API key.
See the [cloud example](./examples/managed_agents_cloud.py) and
[API reference](./API_REFERENCE.md#4-managed-agents-api-mode-b--cloud-sessions).

## Web UI

`claude-rc web` opens [localhost:8765](http://127.0.0.1:8765). Use `--no-open`
to print the URL without launching a browser. `--as-user` implies `--no-open`.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/webui-dark.png">
  <img alt="Session list and live transcript with a tool permission prompt" src="docs/webui-light.png">
</picture>

**The panel has no authentication.** Anyone who can reach it can steer your
sessions and, with `--as-user`, send as you. Keep the default loopback binding.
Behind a proxy, preserve the `Host` header and set `--allow-host` to the proxy's
hostname.

## Credentials

| Credential | Default source | Override |
| --- | --- | --- |
| OAuth token | macOS Keychain first, then `~/.claude/.credentials.json` | `CLAUDE_RC_ACCESS_TOKEN` or `CLAUDE_CODE_OAUTH_TOKEN` |
| Organization | `~/.claude.json` | `CLAUDE_RC_ORG_UUID` |
| Trusted device token | Same store as the login | `CLAUDE_TRUSTED_DEVICE_TOKEN` |

[Token refresh](./API_REFERENCE.md#21-mode-a--remote-control-oauth) updates the
shared login. With `persist_refresh=False`, you may need to sign in again.
[Trusted Devices](./API_REFERENCE.md#34-device-attestation-trusted-devices)
enrollment can email the account owner. Workers that require signatures may
reject this client's unsigned messages.

## Development

```bash
uv run --extra cli --extra test pytest -q   # offline
```

See the [protocol reference](./API_REFERENCE.md) and [runnable examples](./examples/).
Keep the client, credentials and events APIs compatible with
[`claude-remote-bridge`](https://github.com/ThatCrispyToast/g2-claude-remote),
which installs directly from the default branch.

## License

[MITNC-1.0](LICENSE) (MIT + NO CLAUDE). Outside contributions merged before
2026-12-19 remain available under the [MIT License](LICENSE-MIT).
