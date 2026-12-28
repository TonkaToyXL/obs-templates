import importlib.util
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from types import ModuleType

import pytest


BRIDGE_PATH = (
    Path(__file__).resolve().parents[1] / "templates/_shared/bridge/orb-bridge.py"
)


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    root = tmp_path / "template"
    root.mkdir()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("OBS_BRIDGE_PORT", "8765")
    monkeypatch.setenv("OBS_ORB_GAIN", "32")
    monkeypatch.setitem(sys.modules, "websockets", ModuleType("websockets"))
    spec = importlib.util.spec_from_file_location("test_orb_bridge", BRIDGE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ROOT = module.ASSETS = root
    module.BRANDING_DEFAULT_FILE = root / "branding.json"
    module.BRANDING_USER_FILE = root / "branding.user.json"
    module.BRANDING_JS_FILE = root / "overlays/branding.js"
    return module


@pytest.fixture
def request_bridge(bridge):
    with bridge.ThreadingHTTPServer(("127.0.0.1", 0), bridge.BridgeHandler) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        worker.start()

        def request(method, path, *, headers=(), body=None):
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                connection.putrequest(method, path, skip_host=True)
                for name, value in headers:
                    connection.putheader(name, value)
                if body is not None:
                    payload = json.dumps(body).encode()
                    connection.putheader("Content-Type", "application/json")
                    connection.putheader("Content-Length", str(len(payload)))
                else:
                    payload = None
                connection.endheaders(payload)
                with connection.getresponse() as response:
                    return response.status, response.headers, response.read()
            finally:
                connection.close()

        try:
            request.port = server.server_port
            yield request
        finally:
            server.shutdown()
            worker.join()


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.1:8765", "localhost", "LOCALHOST:80", "[::1]", "[::1]:8765"])
def test_accepts_loopback_host(request_bridge, host):
    status, headers, body = request_bridge("GET", "/health.json", headers=[("Host", host)])
    assert status == 200
    assert json.loads(body)["bridge_status"] == "running"
    assert "Access-Control-Allow-Origin" not in headers


@pytest.mark.parametrize("hosts", [(), ("example.com",), ("localhost:65536",), ("localhost", "localhost")])
def test_rejects_invalid_host(request_bridge, hosts):
    for method in ("GET", "HEAD", "OPTIONS", "POST"):
        status, headers, _ = request_bridge(
            method, "/config.json", headers=[("Host", host) for host in hosts]
        )
        assert status == 403
        assert "Access-Control-Allow-Origin" not in headers


@pytest.mark.parametrize("origin", ["http://127.0.0.1:8765", "http://localhost", "http://[::1]:80", "null"])
def test_allows_and_echoes_valid_origin(request_bridge, origin):
    headers = [("Host", "localhost"), ("Origin", origin)]
    for method, code in (("GET", 200), ("OPTIONS", 204)):
        status, response_headers, _ = request_bridge(
            method, "/config.json", headers=headers
        )
        assert status == code
        assert response_headers["Access-Control-Allow-Origin"] == origin
        assert response_headers["Vary"] == "Origin"


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "[::1]"])
def test_allows_config_writes_from_bridge_port(request_bridge, host):
    origin = f"http://{host}:{request_bridge.port}"
    headers = [("Host", "localhost"), ("Origin", origin)]
    for method, code, extra in (
        ("OPTIONS", 204, [("Access-Control-Request-Method", "POST")]),
        ("POST", 200, []),
    ):
        status, response_headers, _ = request_bridge(
            method, "/config.json", headers=headers + extra,
            body={} if method == "POST" else None,
        )
        assert status == code
        assert response_headers["Access-Control-Allow-Origin"] == origin
        assert "POST" in response_headers["Access-Control-Allow-Methods"]


def test_denies_config_writes_from_read_only_origins(request_bridge, bridge):
    other_port = 81 if request_bridge.port == 80 else 80
    for origin in ("null", f"http://127.0.0.1:{other_port}"):
        headers = [("Host", "localhost"), ("Origin", origin)]
        status, response_headers, _ = request_bridge("GET", "/config.json", headers=headers)
        assert status == 200
        assert response_headers["Access-Control-Allow-Origin"] == origin
        assert "POST" not in response_headers["Access-Control-Allow-Methods"]
        status, response_headers, _ = request_bridge(
            "OPTIONS", "/config.json", headers=headers + [("Access-Control-Request-Method", "POST")]
        )
        assert status == 403
        assert "Access-Control-Allow-Origin" not in response_headers
        status, response_headers, _ = request_bridge(
            "POST", "/config.json", headers=headers, body={"brandName": "Ignored"}
        )
        assert status == 403
        assert "Access-Control-Allow-Origin" not in response_headers
    assert not bridge.BRANDING_USER_FILE.exists()


@pytest.mark.parametrize(
    "origins",
    [
        ("",),
        ("http://127.0.0.1.evil.com",),
        ("https://localhost",),
        ("http://localhost/path",),
        ("http://[::1",),
        ("http://localhost", "http://localhost"),
    ],
)
def test_denies_cors_for_disallowed_origin(request_bridge, bridge, origins):
    headers = [("Host", "localhost"), *(("Origin", origin) for origin in origins)]
    for method, code in (("GET", 200), ("OPTIONS", 403), ("POST", 403)):
        status, response_headers, _ = request_bridge(
            method, "/config.json", headers=headers,
            body={"brandName": "Ignored"} if method == "POST" else None,
        )
        assert status == code
        assert response_headers["Vary"] == "Origin"
        assert "Access-Control-Allow-Origin" not in response_headers
    assert not bridge.BRANDING_USER_FILE.exists()


def test_logo_path_stays_in_template(bridge):
    assets = bridge.ROOT / "assets"
    assets.mkdir()
    logo = assets / "logo.png"
    logo.write_bytes(b"image")
    sibling = bridge.ROOT.with_name("template-sibling")
    sibling.mkdir()
    (sibling / "logo.png").write_bytes(b"not public")
    (assets / "external.png").symlink_to(sibling / "logo.png")
    assert bridge.resolve_logo_path("assets/logo.png") == logo
    for path in ("../template-sibling/logo.png", "assets/external.png"):
        with pytest.raises(ValueError, match="template"):
            bridge.resolve_logo_path(path)


def test_static_serving_only_exposes_public_files(request_bridge, bridge, tmp_path):
    public = ("overlays/orb.html", "overlays/overlay.css", "overlays/branding.js",
              "assets/logo.png", "fonts/font.ttf")
    private = (
        "bridge/orb-bridge.py", "overlays/bridge/notes.txt", "overlays/.secret",
        "assets/.hidden/logo.png", "assets/.venv/notes.txt", "assets/venv/notes.txt",
        "overlays/setup.py", "overlays/setup.sh", "overlays/setup.bat",
        "overlays/setup.command", "overlays/bridge.log", "overlays/bridge.pid",
        "overlays/branding-override.json", "branding.user.json",
    )
    for rel in (*public, *private):
        path = bridge.ROOT / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("test fixture")
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"not public")
    (bridge.ROOT / "assets/outside.png").symlink_to(outside)
    (bridge.ROOT / "assets/private.png").symlink_to(bridge.ROOT / private[0])
    headers = [("Host", "localhost")]
    for rel in public:
        assert request_bridge("GET", f"/{rel}", headers=headers)[2] == b"test fixture"
    for rel in (*private, "assets/outside.png", "assets/private.png", "overlays/%2esecret", "overlays/", ""):
        for method in ("GET", "HEAD"):
            assert request_bridge(method, f"/{rel}", headers=headers)[0] == 404


def test_concurrent_config_writes_merge_and_replace_atomically(request_bridge, bridge, monkeypatch):
    bridge.BRANDING_USER_FILE.write_text('{"brandName": "Before"}')
    replace = bridge.os.replace
    writes = []

    def record_replace(source, destination):
        if destination == bridge.BRANDING_USER_FILE:
            assert source.parent == destination.parent
            writes.append((source, json.loads(destination.read_text()), json.loads(source.read_text())))
        replace(source, destination)

    monkeypatch.setattr(bridge.os, "replace", record_replace)
    barrier = threading.Barrier(2, timeout=5)

    def post(body):
        barrier.wait()
        return request_bridge("POST", "/config.json", headers=[("Host", "localhost")], body=body)

    with ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(post, data) for data in ({"tagLine": "First"}, {"accentCyan": "#abc"})]
        assert [job.result()[0] for job in jobs] == [200, 200]

    expected = {"brandName": "Before", "tagLine": "First", "accentCyan": "#aabbcc"}
    assert len(writes) == 2
    assert writes[0][1] == {"brandName": "Before"}
    assert writes[0][2] == writes[1][1]
    assert writes[0][0] != writes[1][0]
    assert not any(source.exists() for source, _, _ in writes)
    assert json.loads(bridge.BRANDING_USER_FILE.read_text()) == expected
    assert json.loads(bridge.BRANDING_JS_FILE.read_text().removeprefix("window.BRANDING = ").rstrip(";\n")) == expected


def test_failed_replace_preserves_config_and_cleans_temporary_file(request_bridge, bridge, monkeypatch):
    bridge.BRANDING_USER_FILE.write_text("{}")

    def fail_replace(*args):
        raise OSError("could not replace file")

    monkeypatch.setattr(bridge.os, "replace", fail_replace)
    status, _, _ = request_bridge(
        "POST", "/config.json", headers=[("Host", "localhost")], body={"tagLine": "New"}
    )
    assert status == 500
    assert bridge.BRANDING_USER_FILE.read_text() == "{}"
    assert list(bridge.ROOT.iterdir()) == [bridge.BRANDING_USER_FILE]
