"""The web-login workaround is opt-in. No network, browser or login required."""

import sys
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from claude_rc import (
    APIError,
    CredentialsError,
    OAuthCredentials,
    RemoteControlClient,
    browser,
    cli,
    cli_user_message,
)

ACK = {"results": [{"event_id": "event", "sequence_num": "42", "duplicate": False}]}


@pytest.fixture
def chromium(monkeypatch, tmp_path):
    """Stand in for the optional extra, including the persistent Chromium context."""
    class Error(Exception):
        pass

    page = Mock()
    page.evaluate.return_value = [200, None, ACK]
    launch = Mock()
    launch.return_value.new_page.return_value = page
    pw = SimpleNamespace(chromium=SimpleNamespace(launch_persistent_context=launch, executable_path="/chromium"))
    manager = Mock()
    manager.return_value.__enter__ = Mock(return_value=pw)
    manager.return_value.__exit__ = Mock(return_value=False)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", SimpleNamespace(sync_playwright=manager, Error=Error))
    monkeypatch.setenv("CLAUDE_RC_BROWSER_PROFILE", str(tmp_path))
    monkeypatch.setenv("CLAUDE_RC_CHROMIUM", "/chromium")
    run = Mock()
    monkeypatch.setattr(browser.subprocess, "run", run)
    return SimpleNamespace(launch=launch, page=page, run=run, error=Error)


def client(**options):
    return RemoteControlClient(OAuthCredentials("code-token", trusted_device_token="device"), "org", **options)


def assert_invisible(launch):
    options = launch.call_args.kwargs
    if sys.platform == "linux":
        assert "--ozone-platform=headless" in options["args"]
        assert not any(k in options["env"] for k in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET"))
    else:
        assert options["headless"] is True


def test_no_display_after_login(monkeypatch):
    monkeypatch.setattr(browser.sys, "platform", "linux")
    for key in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET"):
        monkeypatch.setenv(key, "visible")
    options = browser._headless_options()
    assert "--ozone-platform=headless" in options["args"]
    assert not any(k in options["env"] for k in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET"))
    for platform in ("darwin", "win32"):
        monkeypatch.setattr(browser.sys, "platform", platform)
        assert browser._headless_options() == {"headless": True}


def test_oauth_is_default_even_when_the_browser_is_signed_in(chromium, monkeypatch):
    with client() as rc:
        request = Mock(return_value=httpx.Response(200, json=ACK))
        monkeypatch.setattr(rc._http, "request", request)
        assert rc.send_message("cse_x", "hi") == ACK
    assert request.call_args.kwargs["headers"]["Authorization"] == "Bearer code-token"
    chromium.launch.assert_not_called()
    chromium.run.assert_not_called()


def test_browser_login_is_the_only_visible_launch_and_checks_access_headlessly(chromium, tmp_path):
    chromium.page.evaluate.return_value = [200, None, {"data": []}]
    browser.browser_login("org")
    args = chromium.run.call_args.args[0]
    assert args[0] == "/chromium" and f"--user-data-dir={tmp_path}" in args
    assert args[-1] == "https://claude.ai/code"
    assert_invisible(chromium.launch)
    assert chromium.launch.call_args.args[0] == tmp_path
    assert chromium.page.evaluate.call_args.args[1]["body"] is None
    chromium.launch.return_value.close.assert_called_once()


def test_person_message_uses_only_the_web_login_and_preserves_payload(chromium, monkeypatch):
    with client(as_user=True, timeout=12) as rc:
        request = Mock(return_value=httpx.Response(200, json=ACK))
        monkeypatch.setattr(rc._http, "request", request)
        text = "don't interpolate </script>\n世界"
        assert rc.send_message("cse_x", text, message_uuid="u", attachments=[{"file_uuid": "f"}]) == ACK
        request.assert_not_called()
        rc.interrupt("cse_x")
        assert request.call_count == 1
        assert request.call_args.kwargs["json"]["events"][0]["payload"]["type"] == "control_request"
    chromium.run.assert_not_called()
    assert chromium.launch.call_count == 1
    assert_invisible(chromium.launch)
    script, args = chromium.page.evaluate.call_args.args
    assert text not in script
    assert args["timeout"] == 12000
    assert args["headers"] == {"Content-Type": "application/json", "anthropic-version": "2023-06-01",
                               "anthropic-client-platform": "web_claude_ai", "x-organization-uuid": "org"}
    assert args["body"] == {"session_id": "cse_x", "events": [
        {"payload": cli_user_message(text, message_uuid="u", attachments=[{"file_uuid": "f"}])}]}
    chromium.launch.return_value.close.assert_called_once()


def test_browser_ack_resumes_oauth_stream_and_raw_batches_keep_uuids(chromium, monkeypatch):
    with client(as_user=True) as rc:
        monkeypatch.setattr(rc, "stream_events", Mock(return_value=iter([])))
        assert rc.send_and_collect("session_x", "hi") == []
        rc.stream_events.assert_called_once_with("session_x", from_sequence_num=41)
        original = cli_user_message("one")
        rc.send_events("cse_x", iter([original, cli_user_message("two", message_uuid="u")]))
        first, second = chromium.page.evaluate.call_args.args[1]["body"]["events"]
        assert first["payload"]["uuid"] and "uuid" not in original
        assert second["payload"]["uuid"] == "u"
        with pytest.raises(ValueError, match="separate"):
            rc.send_events("cse_x", [original, {"type": "control_request"}])
        with pytest.raises(APIError, match="session id"):
            rc.send_raw("../other", original)
    assert chromium.launch.call_count == 2


@pytest.mark.parametrize("result,err", [
    (None, CredentialsError), ([401, None, {}], CredentialsError),
    ([403, None, None], CredentialsError), ([200, None, None], CredentialsError),
    ([409, "rid", {"error": {"message": "inactive"}}], APIError), ([200, None, {}], APIError),
])
def test_refusal_never_retries_or_changes_sender(chromium, monkeypatch, result, err):
    chromium.page.evaluate.return_value = result
    with client(as_user=True) as rc:
        monkeypatch.setattr(rc, "_request", Mock(side_effect=AssertionError("OAuth fallback")))
        with pytest.raises(err):
            rc.send_message("cse_x", "hi")
    assert chromium.page.evaluate.call_count == 1
    chromium.launch.return_value.close.assert_called_once()
    chromium.run.assert_not_called()


def test_browser_failure_hides_private_data_and_closes(chromium, monkeypatch):
    chromium.page.evaluate.side_effect = chromium.error("private page text")
    with client(as_user=True) as rc:
        monkeypatch.setattr(rc, "_request", Mock(side_effect=AssertionError("OAuth fallback")))
        with pytest.raises(APIError, match="before resending") as caught:
            rc.send_message("cse_x", "hi")
    assert "private" not in str(caught.value)
    chromium.launch.return_value.close.assert_called_once()
    chromium.run.assert_not_called()


def test_missing_login_or_extra_never_opens_a_window(chromium, tmp_path, monkeypatch):
    with client(as_user=True) as rc:
        monkeypatch.setenv("CLAUDE_RC_BROWSER_PROFILE", str(tmp_path / "missing"))
        with pytest.raises(CredentialsError, match="browser-login"):
            rc.send_message("cse_x", "hi")
        monkeypatch.setenv("CLAUDE_RC_BROWSER_PROFILE", str(tmp_path))
        monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
        with pytest.raises(CredentialsError, match="playwright install"):
            rc.send_message("cse_x", "hi")
    chromium.launch.assert_not_called()
    chromium.run.assert_not_called()


def test_cli_user_mode_is_explicit_and_does_not_open_the_web_panel(monkeypatch):
    for command in ("send cse_x hello", "repl cse_x", "web"):
        assert not cli.build_parser().parse_args(command.split()).as_user
        assert cli.build_parser().parse_args([*command.split(), "--as-user"]).as_user

    serve = Mock()
    monkeypatch.setattr("claude_rc.webui.serve", serve)
    monkeypatch.setattr(cli, "RemoteControlClient", client)
    assert cli.main(["web", "--as-user"]) == 0
    assert serve.call_args.kwargs["client"].as_user
    assert not serve.call_args.kwargs["open_browser"]
