"""Reactor binds loopback, trusts no browser origin, and refuses unauthenticated
mutations -- on both of its servers."""
from __future__ import annotations

import inspect

import pytest

from reactor_core.utils import control_plane as cp

KEY = "k3y-for-tests"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for name in (cp.ENV_API_KEY, cp.ENV_CORS_ORIGINS, "REACTOR_HOST", "REACTOR_CORE_HOST",
                 "JARVIS_CONTROL_PLANE_SECRET", "JARVIS_ROOT_SESSION_ID"):
        monkeypatch.delenv(name, raising=False)


def _headers(**h):
    return lambda name: h.get(name.replace("-", "_"))


# -- bind ------------------------------------------------------------------

def test_bind_defaults_to_loopback():
    assert cp.bind_host("REACTOR_HOST") == "127.0.0.1"


def test_the_operator_can_name_an_interface(monkeypatch):
    monkeypatch.setenv("REACTOR_HOST", "10.0.0.5")
    assert cp.bind_host("REACTOR_HOST") == "10.0.0.5"


def test_every_server_default_is_loopback():
    import run_reactor
    assert run_reactor.ReactorCoreConfig().host == "127.0.0.1"
    from reactor_core.config import base_config
    src = inspect.getsource(base_config)
    assert '"0.0.0.0"' not in src


# -- CORS ------------------------------------------------------------------

def test_no_origin_is_allowed_by_default():
    assert cp.cors_origins() == []


def test_a_wildcard_is_refused(monkeypatch):
    monkeypatch.setenv(cp.ENV_CORS_ORIGINS, "*, http://localhost:3000 ,")
    assert cp.cors_origins() == ["http://localhost:3000"]


# -- mutation --------------------------------------------------------------

@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS", "get"])
def test_reads_need_no_credential(method):
    assert cp.authorize(method, _headers()).ok


def test_an_unconfigured_server_refuses_every_mutation():
    d = cp.authorize("POST", _headers(Authorization="Bearer anything"))
    assert not d.ok and d.status == 503 and cp.ENV_API_KEY in d.reason


@pytest.mark.parametrize("auth", [None, "", "Bearer", "Bearer wrong", f"Basic {KEY}", KEY])
def test_a_missing_or_wrong_credential_is_refused(monkeypatch, auth):
    monkeypatch.setenv(cp.ENV_API_KEY, KEY)
    d = cp.authorize("POST", _headers(Authorization=auth))
    assert not d.ok and d.status == 401 and KEY not in d.reason


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_the_bearer_key_admits_mutations(monkeypatch, method):
    monkeypatch.setenv(cp.ENV_API_KEY, KEY)
    assert cp.authorize(method, _headers(Authorization=f"Bearer {KEY}")).ok


def test_the_root_supervisor_hmac_admits_mutations(monkeypatch):
    from managed_mode import build_hmac_auth
    monkeypatch.setenv("JARVIS_CONTROL_PLANE_SECRET", "cp-secret")
    monkeypatch.setenv("JARVIS_ROOT_SESSION_ID", "sess-1")
    assert cp.authorize("POST", _headers(X_Root_Auth=build_hmac_auth("sess-1", "cp-secret"))).ok
    assert not cp.authorize("POST", _headers(X_Root_Auth=build_hmac_auth("sess-1", "other"))).ok


def test_a_faulting_header_lookup_refuses(monkeypatch):
    monkeypatch.setenv(cp.ENV_API_KEY, KEY)

    def boom(_name):
        raise RuntimeError("x")
    assert not cp.authorize("POST", boom).ok


# -- the servers -----------------------------------------------------------

def test_the_fastapi_server_refuses_unauthenticated_mutation(monkeypatch):
    testclient = pytest.importorskip("fastapi.testclient")
    from reactor_core.api import server
    client = testclient.TestClient(server.app)
    monkeypatch.setenv(cp.ENV_API_KEY, KEY)
    r = client.post("/api/v1/scheduler/trigger", json={})
    assert r.status_code == 401
    r = client.post("/api/v1/experiences/stream", json={},
                    headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401
    r = client.options("/health", headers={"Origin": "http://evil.example",
                                           "Access-Control-Request-Method": "POST"})
    assert r.headers.get("access-control-allow-origin") not in ("*", "http://evil.example")
    assert server.ServerConfig.HOST == "127.0.0.1"


def test_the_aiohttp_server_installs_the_same_check():
    import run_reactor
    src = inspect.getsource(run_reactor)
    assert "web.Application(middlewares=[control_plane])" in src
    assert "authorize(request.method" in src
