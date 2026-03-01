"""Smoke tests for aura_proxy.

Run with:
    pytest test_main.py -v

Requires:
    pip install -r requirements-dev.txt
"""
import os
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("OPENAI_API_KEY", "sk-test")

import main  # noqa: E402  (env var must be set before import)


@pytest.fixture(autouse=True)
def clear_sessions():
    """Isolate each test by resetting in-memory session state."""
    main.SESSIONS.clear()
    yield
    main.SESSIONS.clear()


@pytest.fixture()
def client():
    return TestClient(main.app)


@pytest.fixture()
def mock_openai():
    """Return a mock that stands in for client.chat.completions.create."""
    result = MagicMock()
    result.choices[0].message.content = "Mock reply"
    with patch.object(main.client.chat.completions, "create", return_value=result) as m:
        yield m


# ====== /health ======

def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"ok": True}


# ====== /v1/guard/chat — happy path ======

def test_chat_creates_session_and_returns_response(client, mock_openai):
    payload = {
        "session_id": "sess-1",
        "messages": [{"role": "user", "content": "Hello"}],
    }
    r = client.post("/v1/guard/chat", json=payload)
    assert r.status_code == 200
    body = r.json()
    assert body["content"] == "Mock reply"
    assert 0.0 <= body["integrity"] <= 100.0
    assert body["status"] in ("STABLE", "COLLAPSED")
    assert "id" in body


def test_chat_custom_model_forwarded(client, mock_openai):
    payload = {
        "session_id": "sess-model",
        "model": "gpt-4o",
        "messages": [{"role": "user", "content": "Hi"}],
    }
    client.post("/v1/guard/chat", json=payload)
    call_kwargs = mock_openai.call_args
    assert call_kwargs.kwargs["model"] == "gpt-4o"


def test_chat_default_model_is_gpt4o_mini(client, mock_openai):
    payload = {
        "session_id": "sess-default",
        "messages": [{"role": "user", "content": "Hi"}],
    }
    client.post("/v1/guard/chat", json=payload)
    assert mock_openai.call_args.kwargs["model"] == "gpt-4o-mini"


# ====== /v1/guard/chat — integrity & collapse ======

def test_chat_integrity_decreases_each_request(client, mock_openai):
    payload = {"session_id": "sess-drain", "messages": [{"role": "user", "content": "x"}]}
    r1 = client.post("/v1/guard/chat", json=payload)
    r2 = client.post("/v1/guard/chat", json=payload)
    assert r1.json()["integrity"] > r2.json()["integrity"]


def test_chat_collapsed_session_returns_403(client):
    main.SESSIONS["dead"] = main.AuraState("dead")
    main.SESSIONS["dead"].integrity = 0.0
    main.SESSIONS["dead"].status = "COLLAPSED"

    r = client.post(
        "/v1/guard/chat",
        json={"session_id": "dead", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 403


def test_chat_session_eventually_collapses(client, mock_openai):
    """Drive integrity to zero and confirm the proxy returns 403."""
    main.SESSIONS["low"] = main.AuraState("low")
    main.SESSIONS["low"].integrity = 3.0  # will hit 0 within a few hits (stress 1-4)

    payload = {"session_id": "low", "messages": [{"role": "user", "content": "x"}]}
    statuses = set()
    for _ in range(20):
        r = client.post("/v1/guard/chat", json=payload)
        statuses.add(r.status_code)
        if r.status_code == 403:
            break
    assert 403 in statuses, "Session never collapsed to 403"


def test_independent_sessions_have_independent_integrity(client, mock_openai):
    payload_a = {"session_id": "a", "messages": [{"role": "user", "content": "hi"}]}
    payload_b = {"session_id": "b", "messages": [{"role": "user", "content": "hi"}]}
    client.post("/v1/guard/chat", json=payload_a)
    client.post("/v1/guard/chat", json=payload_a)
    client.post("/v1/guard/chat", json=payload_a)
    client.post("/v1/guard/chat", json=payload_b)  # only 1 request for b
    assert main.SESSIONS["a"].integrity < main.SESSIONS["b"].integrity


# ====== /v1/items/pricing ======

def test_list_item_prices_returns_seeded_data(client):
    r = client.get("/v1/items/pricing")
    assert r.status_code == 200
    body = r.json()
    assert "Spike S" in body
    assert body["Spike S"]["buy_price"] == 34.90
    assert body["Spike S"]["sell_price"] == 45.19
    assert body["Spike S"]["margin_pct"] == 29


def test_get_item_price_known_item(client):
    r = client.get("/v1/items/pricing/Carbon")
    assert r.status_code == 200
    body = r.json()
    assert body["buy_price"] == 154.30
    assert body["sell_price"] == 242.10
    assert body["margin_pct"] == 56


def test_get_item_price_unknown_item_returns_404(client):
    r = client.get("/v1/items/pricing/NonExistentItem12345")
    assert r.status_code == 404


def test_update_item_price(client):
    payload = {"buy_price": 500.00, "sell_price": 1000.00, "margin_pct": 100}
    r = client.put("/v1/items/pricing/Carbon", json=payload)
    assert r.status_code == 200
    body = r.json()
    assert body["buy_price"] == 500.00
    assert body["sell_price"] == 1000.00
    assert body["margin_pct"] == 100


def test_update_item_price_creates_new_item(client):
    payload = {"buy_price": 1000.00, "sell_price": 2000.00, "margin_pct": 100}
    r = client.put("/v1/items/pricing/Brand New Item", json=payload)
    assert r.status_code == 200
    r2 = client.get("/v1/items/pricing/Brand New Item")
    assert r2.status_code == 200
    assert r2.json()["buy_price"] == 1000.00


# ====== AuraState unit tests ======

def test_aura_state_initial_values():
    s = main.AuraState("test")
    assert s.integrity == 100.0
    assert s.status == "STABLE"


def test_aura_state_degrade_reduces_integrity():
    s = main.AuraState("test")
    s.degrade(10.0)
    assert s.integrity == 90.0
    assert s.status == "STABLE"


def test_aura_state_degrade_clamps_at_zero():
    s = main.AuraState("test")
    s.degrade(200.0)
    assert s.integrity == 0.0


def test_aura_state_collapses_when_zero():
    s = main.AuraState("test")
    s.degrade(100.0)
    assert s.status == "COLLAPSED"
