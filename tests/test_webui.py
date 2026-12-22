"""The web panel's HTTP surface, served for real on a loopback port over a stub client."""
import http.client
import json
import threading
import urllib.request

import pytest

from claude_rc.events import Event
from claude_rc.webui import _Handler, _RCServer, event_to_dict


class _StubRC:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def call(*args, **kw):
            self.calls.append((name, args, kw))
            return {"sessions": [{"id": "cse_a"}], "pin_session": {"tags": ["ui:pinned"]},
                    "unpin_session": {"tags": []}}.get(name)
        return call


@pytest.fixture
def panel():
    rc = _StubRC()
    httpd = _RCServer(("127.0.0.1", 0), _Handler, rc, verbose=False)
    threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True).start()

    def call(path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{httpd.server_address[1]}{path}", data=data)
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read())

    yield rc, call
    httpd.shutdown()
    httpd.server_close()


def test_session_list_is_active_unless_asked(panel):
    rc, call = panel
    assert call("/api/sessions") == {"sessions": [{"id": "cse_a"}]}
    call("/api/sessions?all=1")
    assert [kw["statuses"] for _, _, kw in rc.calls] == ["active", None]


def test_pin_archive_and_mark_read_routes(panel):
    rc, call = panel
    assert call("/api/sessions/cse_a/pin", {"pinned": True}) == {"ok": True, "tags": ["ui:pinned"]}
    assert call("/api/sessions/cse_a/pin", {"pinned": False})["tags"] == []
    call("/api/sessions/cse_a/archive", {})
    call("/api/sessions/cse_a/unarchive", {})
    call("/api/sessions/cse_a/mark_read", {"event_id": "e-1"})
    assert [(name, args) for name, args, _ in rc.calls] == [
        ("pin_session", ("cse_a",)), ("unpin_session", ("cse_a",)), ("archive_session", ("cse_a",)),
        ("unarchive_session", ("cse_a",)), ("mark_read", ("cse_a", "e-1")),
    ]


def test_event_json_says_when_a_prompt_is_settled():
    withdrawn = Event.from_wire({"source": "worker", "payload": {"type": "control_cancel_request", "request_id": "p1"}})
    assert {k: event_to_dict(withdrawn)[k] for k in ("settles_prompt", "request_id")} == {
        "settles_prompt": True, "request_id": "p1"}


# --- who may ask --------------------------------------------------------------------
def _ask(httpd, method, path, **headers):
    addr = httpd.server_address[0].replace("0.0.0.0", "127.0.0.1")
    conn = http.client.HTTPConnection(addr, httpd.server_address[1], timeout=5)
    conn.putrequest(method, path, skip_host=True)
    headers.setdefault("Host", f"127.0.0.1:{httpd.server_address[1]}")
    for name, value in {"Content-Length": "2", **headers}.items():
        conn.putheader(name, value)
    conn.endheaders(b"{}")
    resp = conn.getresponse()
    resp.read()  # or closing resets the connection under the server
    conn.close()
    return resp.status


@pytest.fixture
def serving():
    started = []

    def start(addr="127.0.0.1", **kw):
        rc = _StubRC()
        httpd = _RCServer((addr, 0), _Handler, rc, verbose=False, **kw)
        threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True).start()
        started.append(httpd)
        return rc, httpd

    yield start
    for httpd in started:
        httpd.shutdown()
        httpd.server_close()


def test_another_sites_page_cannot_steer(serving):
    """The panel has no login of its own, and a browser sends a cross-site POST
    without asking first: only the page the panel served may use it."""
    rc, httpd = serving()
    here = f"127.0.0.1:{httpd.server_address[1]}"
    path = "/api/sessions/cse_a/interrupt"
    for origin in ("https://evil.example", "null", "http://127.0.0.1:1", f"http://{here}.evil.example"):
        assert _ask(httpd, "POST", path, Origin=origin) == 403
    assert rc.calls == []
    assert _ask(httpd, "POST", path, Origin=f"http://{here}") == 200
    assert _ask(httpd, "POST", path) == 200  # curl and scripts name no origin


def test_a_name_pointed_at_loopback_is_not_the_panel(serving):
    """DNS rebinding: the site's own name resolves to 127.0.0.1, so the browser
    calls it same-origin, but the Host header still gives the name away."""
    rc, httpd = serving(allow_hosts=["Box.Example.ts.net"])
    port = httpd.server_address[1]
    for host in ("evil.example", f"evil.example:{port}", "", "[", "127.0.0.1.evil.example"):
        for method, path in (("GET", "/api/sessions"), ("POST", "/api/sessions/cse_a/interrupt")):
            assert _ask(httpd, method, path, Host=host, Origin=f"http://{host}") == 403
    assert rc.calls == []
    for host in (f"localhost:{port}", f"[::1]:{port}", "LOCALHOST", "box.example.ts.net"):
        assert _ask(httpd, "POST", "/api/sessions/cse_a/interrupt", Host=host, Origin=f"http://{host}") == 200
    _, httpd = serving("127.0.0.2")  # all of 127/8 is loopback
    assert _ask(httpd, "GET", "/api/sessions", Host="evil.example") == 403
    assert _ask(httpd, "GET", "/api/sessions", Host="127.0.0.2") == 200


@pytest.mark.parametrize("given, host", [
    *((g, "box.lan:8443") for g in ("box.lan", "box.lan:8443", "https://box.lan:8443/", "BOX.lan")),
    *((g, "[fd7a::1]:8443") for g in ("fd7a::1", "[fd7a::1]", "FD7A:0::1")),
])
def test_named_hosts_are_the_only_ones_on_any_address(serving, given, host):
    _, httpd = serving("0.0.0.0", allow_hosts=[given])
    assert _ask(httpd, "GET", "/api/sessions", Host=host) == 200
    assert _ask(httpd, "GET", "/api/sessions", Host="evil.example") == 403


@pytest.mark.parametrize("given", ["", ":80", "http://"])
def test_a_host_that_names_nothing_is_an_error(given, capsys):
    from claude_rc import cli

    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["web", "--allow-host", given])
    assert "--allow-host" in capsys.readouterr().err


def test_loopback_is_the_address_bound_however_it_is_spelt(serving):
    _, httpd = serving("LOCALHOST")
    assert _ask(httpd, "GET", "/api/sessions", Host="evil.example") == 403
    assert _ask(httpd, "GET", "/api/sessions", Host="localhost") == 200


def test_the_page_cannot_be_framed(serving):
    """Under another site's page, a click meant for that one would land on Allow."""
    _, httpd = serving()
    with urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_address[1]}/", timeout=5) as resp:
        assert resp.headers["X-Frame-Options"] == "DENY"


def test_ipv6_loopback(serving):
    try:
        _, httpd = serving("::1")
    except OSError:
        pytest.skip("no IPv6 here")
    port = httpd.server_address[1]
    with urllib.request.urlopen(f"http://[::1]:{port}/api/sessions", timeout=5) as resp:
        assert resp.status == 200


def test_a_panel_opened_to_the_network_takes_any_name_but_not_any_page(serving):
    _, httpd = serving("0.0.0.0")
    path = "/api/sessions/cse_a/interrupt"
    assert _ask(httpd, "POST", path, Host="box.lan:8765", Origin="http://box.lan:8765") == 200
    assert _ask(httpd, "POST", path, Host="box.lan:8765", Origin="https://evil.example") == 403
