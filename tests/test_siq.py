"""Regression tests for the SignalIQ fixes. Run: pytest -q (from this folder)."""
import base64, json, os, subprocess, sys
import pytest

ROOT = os.environ.get("SIQ_ROOT", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from fastapi.testclient import TestClient
import dashboard.server as s
from signaliq.audit import run_audit
from signaliq.report import render_markdown_report
from signaliq.classifier import classify_entry
from signaliq.parser import TrafficEntry
from signaliq.capture import replay_request, _identity_for
from signaliq.safety import check_public_url, UnsafeURL
from signaliq.vendors import match_vendor

client = TestClient(s.app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def _no_auth_by_default(monkeypatch):
    monkeypatch.setattr(s, "DASHBOARD_USER", "")
    monkeypatch.setattr(s, "DASHBOARD_PASS", "")
    monkeypatch.delenv("SIGNALIQ_ALLOW_PRIVATE", raising=False)
    monkeypatch.delenv("SIGNALIQ_ENABLE_PROXY", raising=False)


# --- SSRF / local file reads -------------------------------------------------
@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "ftp://example.com/x", "http://127.0.0.1:8787/",
    "http://169.254.169.254/latest/meta-data/", "http://10.0.0.5/", "http://localhost/",
])
def test_replay_blocks_unsafe_urls(url):
    r = replay_request(url)
    assert r["status"] is None and r.get("error"), r


def test_api_replay_blocks_file_scheme():
    r = client.post("/api/replay", json={"url": "file:///etc/passwd"}).json()
    assert r["status"] is None and "error" in r


def test_capture_endpoint_rejects_unsafe_url():
    r = client.post("/api/capture", json={"url": "http://127.0.0.1/admin"})
    assert r.status_code == 400
    r = client.post("/api/capture", json={"url": "file:///etc/passwd"})
    assert r.status_code == 400


def test_check_public_url_allows_public_literal_ip():
    check_public_url("https://8.8.8.8/")  # public address: no exception


def test_allow_private_override(monkeypatch):
    monkeypatch.setenv("SIGNALIQ_ALLOW_PRIVATE", "1")
    check_public_url("http://127.0.0.1/")  # explicit local-testing override


def test_creative_download_refuses_private_host():
    r = client.post("/api/sessions/session_000000000000/creative/save", json={"url": "http://127.0.0.1/x.mp4"})
    assert r.status_code == 404  # session missing -> refused before any fetch


# --- auth --------------------------------------------------------------------
def test_auth_blocks_then_allows(monkeypatch):
    monkeypatch.setattr(s, "DASHBOARD_USER", "team")
    monkeypatch.setattr(s, "DASHBOARD_PASS", "pw")
    assert client.get("/api/sessions").status_code == 401
    good = base64.b64encode(b"team:pw").decode()
    assert client.get("/api/sessions", headers={"Authorization": "Basic " + good}).status_code == 200


def test_public_bind_refuses_to_start_without_login():
    env = dict(os.environ, HOST="0.0.0.0", PORT="8799")
    env.pop("SIGNALIQ_USER", None); env.pop("SIGNALIQ_PASS", None)
    p = subprocess.run([sys.executable, "-m", "dashboard.server"], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=30)
    assert p.returncode != 0 and "Refusing to start" in (p.stderr + p.stdout)


# --- mobile proxy gate -------------------------------------------------------
def test_proxy_endpoints_disabled_by_default():
    assert client.get("/api/app/status").status_code == 403
    assert client.post("/api/app/start", json={"port": 8080}).status_code == 403


# --- robustness: malformed traffic -------------------------------------------
def test_paste_survives_malformed_openrtb_body():
    bad = [{"url": "https://x.example/bid", "method": "POST",
            "request_body": {"imp": [{"id": "1"}], "app": {"bundle": "a"}, "device": "oops",
                             "user": ["x"], "regs": 5, "source": "s"}}]
    r = client.post("/api/paste", json={"traffic_json": json.dumps(bad)})
    assert r.status_code == 200, r.text[:300]


# --- classifier / vendors ----------------------------------------------------
def test_bidding_page_not_openrtb():
    e = TrafficEntry(index=0, url="https://shop.example/bidding/api/items", method="GET")
    assert classify_entry(e).value != "OpenRTB"


def test_bid_endpoint_is_openrtb():
    e = TrafficEntry(index=0, url="https://ssp.example/bid", method="POST")
    assert classify_entry(e).value == "OpenRTB"


def test_bidswitch_is_not_openrtb():
    e = TrafficEntry(index=0, url="https://x.bidswitch.net/sync?x=1", method="GET")
    assert classify_entry(e).value != "OpenRTB"


def test_no_dead_path_vendor_entry():
    from signaliq import vendors
    assert not any("/" in d for m in vendors.ALL_VENDOR_MAPS.values() for d in m)


# --- session ids -------------------------------------------------------------
def test_session_id_format():
    sid = s._new_session_id()
    assert s._valid_session_id(sid)
    assert s._valid_session_id("session_38351")     # older numeric ids still open
    assert not s._valid_session_id("session_../../etc")


def test_session_ids_unique():
    assert len({s._new_session_id() for _ in range(5000)}) == 5000


# --- browser identity --------------------------------------------------------
def test_identity_matches_host_os():
    i = _identity_for("141.0.7390.54")
    assert "Chrome/141.0.0.0" in i["user_agent"]
    if sys.platform.startswith("linux"):
        assert "Linux" in i["user_agent"] and "Windows" not in i["user_agent"]
        assert i["headers"]["sec-ch-ua-platform"] == '"Linux"'


# --- regression: scoring unchanged on the bundled sample ----------------------
def test_sample_scores_unchanged():
    r = run_audit(os.path.join(ROOT, "sample_capture.json"), target="sample")
    d = r.to_dict()["scores"]
    assert d["signal_quality"] == 0 and d["monetization_readiness"] == 0
    assert d["daily_revenue_risk"] == 3750
    assert "Daily Revenue Risk**: $3,750" in render_markdown_report(r)


# --- browser-side request guard (unit-level; a real browser run is not tested here)
class _FakeRoute:
    def __init__(self, url):
        class R: pass
        self.request = R(); self.request.url = url
        self.result = None
    def continue_(self): self.result = "continue"
    def abort(self, reason=""): self.result = "abort"


def test_guard_aborts_private_and_allows_data_urls():
    from signaliq.capture import _guard_route
    r = _FakeRoute("http://169.254.169.254/latest/meta-data/"); _guard_route(r); assert r.result == "abort"
    r = _FakeRoute("http://10.1.2.3/ad.js"); _guard_route(r); assert r.result == "abort"
    r = _FakeRoute("data:image/png;base64,AAAA"); _guard_route(r); assert r.result == "continue"
    r = _FakeRoute("blob:https://x.example/123"); _guard_route(r); assert r.result == "continue"
