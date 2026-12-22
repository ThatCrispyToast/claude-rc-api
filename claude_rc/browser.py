"""Optional claude.ai login for human-authored Remote Control messages.

Only browser_login opens a window. Chromium owns the profile and the cookies.
A send runs the same-origin request inside a headless tab, without passing
Claude Code's bearer to the page or reading browser credentials into Python.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from .client import ANTHROPIC_VERSION, CLIENT_PLATFORM, APIError
from .credentials import CredentialsError

# Chromium allows one process per profile. Serialize sends from the web UI's
# request threads, and release the profile between calls for other clients.
_profile_lock = threading.Lock()
_LOGIN = "Run claude-rc browser-login and sign in to claude.ai with your Claude Code account."
_INSTALL = "Install claude-rc-api[browser] and run playwright install chromium."

# Pass the body as data. Neither message text nor session ids become JavaScript.
_FETCH = """
async ({body, headers, timeout}) => {
    if (location.origin !== "https://claude.ai") return null;
    const path = body ? "/v1/code/sessions/" + encodeURIComponent(body.session_id) + "/events"
                      : "/v1/code/sessions?limit=1";
    const response = await fetch(path, {
        method: body ? "POST" : "GET", mode: "same-origin", credentials: "same-origin",
        redirect: "error", headers, body: body ? JSON.stringify(body) : undefined,
        signal: AbortSignal.timeout(timeout),
    });
    const data = await response.json().catch(() => null);
    return [response.status, response.headers.get("request-id"), data];
}
"""


def _profile() -> Path:
    return Path(os.environ.get("CLAUDE_RC_BROWSER_PROFILE") or "~/.config/claude-rc/browser").expanduser().resolve()


def _playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise CredentialsError(_INSTALL) from None
    return sync_playwright()


def _executable(pw) -> str:
    override = os.environ.get("CLAUDE_RC_CHROMIUM")
    if override:
        return override
    bundled = pw.chromium.executable_path
    if Path(bundled).is_file():
        return bundled
    return shutil.which("chromium") or bundled


def _headless_options() -> dict:
    if sys.platform != "linux":
        return {"headless": True}
    # Linux Chromium can render entirely in memory with Ozone. The ordinary
    # --headless launch received a verification page even after sign-in.
    # Remove display access too, so a build without this backend fails closed.
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET")}
    return {"headless": False, "args": ["--ozone-platform=headless"], "env": env}


def browser_login(org_uuid: str | None = None) -> None:
    """Open a dedicated Chromium profile for interactive sign-in. After the
    window closes, verify the saved login using the same headless path as sends."""
    profile = _profile()
    profile.mkdir(mode=0o700, parents=True, exist_ok=True)
    with _playwright() as pw:
        executable = _executable(pw)
    try:
        subprocess.run(
            [executable, f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
             "--disable-background-mode",
             "https://claude.ai/code"],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.CalledProcessError):
        raise CredentialsError(f"Could not open Chromium for sign-in. Check your display. {_INSTALL}") from None
    browser_request(None, org_uuid, 30.0)


def browser_request(body: dict | None, org_uuid: str | None, timeout: float) -> dict:
    """A read-only login check (no body), or one message POST. Never retry a
    failed send with OAuth, which would change the sender or send it twice."""
    profile = _profile()
    if not profile.is_dir():
        raise CredentialsError(_LOGIN)
    if body is not None and not re.fullmatch(r"(?:cse|session)_[a-zA-Z0-9_-]+", body["session_id"]):
        raise APIError(400, "Expected a Remote Control session id")
    headers = {
        "Content-Type": "application/json",
        "anthropic-version": ANTHROPIC_VERSION,
        "anthropic-client-platform": CLIENT_PLATFORM,
    }
    if org_uuid:
        headers["x-organization-uuid"] = org_uuid
    ms = max(1, int(timeout * 1000))
    with _profile_lock, _playwright() as pw:
        from playwright.sync_api import Error

        try:
            context = pw.chromium.launch_persistent_context(
                profile, executable_path=_executable(pw), chromium_sandbox=True, timeout=ms,
                # Keep the same OS credential store as the interactive login.
                ignore_default_args=["--password-store=basic", "--use-mock-keychain"],
                **_headless_options(),
            )
        except Error:
            raise CredentialsError(
                f"Cannot open headless Chromium. Close other uses of its profile. {_INSTALL}"
            ) from None
        try:
            page = context.new_page()
            page.goto("https://claude.ai/code", wait_until="domcontentloaded", timeout=ms)
            result = page.evaluate(_FETCH, {"body": body, "headers": headers, "timeout": ms})
        except Error:
            raise APIError(502, "Browser request failed. Check the session before resending.") from None
        finally:
            context.close()

    if not result:
        raise CredentialsError(_LOGIN)
    status, request_id, data = result
    if status == 401 or (data is None and status in (200, 403)):
        raise CredentialsError(f"Browser sign-in or verification required. {_LOGIN}")
    if status not in (200, 201):
        error = data.get("error") if isinstance(data, dict) else None
        message = error.get("message") if isinstance(error, dict) else None
        raise APIError(status, message or "Browser request refused", request_id)
    key = "results" if body else "data"
    if not isinstance(data, dict) or not isinstance(data.get(key), list):
        raise APIError(502, "Unexpected browser response. Check the session before resending.", request_id)
    return data
