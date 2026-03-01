"""Smoke tests for aura_proxy.

Run with:
    pytest test_main.py -v

Requires:
    pip install -r requirements-dev.txt
"""
import json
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


# ====== LSP helpers ======

_POS = {"line": 0, "character": 4}
_RANGE = {"start": _POS, "end": {"line": 0, "character": 7}}
_LSP_BODY = {"session_id": "lsp-sess", "uri": "file:///test.py", "content": "def foo():\n    pass\n"}


def _set_mock_json(mock_openai, payload: dict):
    result = MagicMock()
    result.choices[0].message.content = json.dumps(payload)
    mock_openai.return_value = result


# ====== LSP /v1/lsp/definition ======

def test_lsp_definition_returns_locations(client, mock_openai):
    loc = {"uri": "file:///test.py", "range": _RANGE}
    _set_mock_json(mock_openai, {"locations": [loc]})
    r = client.post("/v1/lsp/definition", json={**_LSP_BODY, "position": _POS})
    assert r.status_code == 200
    body = r.json()
    assert "locations" in body
    assert len(body["locations"]) == 1
    assert "integrity" in body and "status" in body and "id" in body


def test_lsp_type_definition_returns_locations(client, mock_openai):
    _set_mock_json(mock_openai, {"locations": []})
    r = client.post("/v1/lsp/type-definition", json={**_LSP_BODY, "position": _POS})
    assert r.status_code == 200
    assert r.json()["locations"] == []


# ====== LSP /v1/lsp/references ======

def test_lsp_references_returns_locations(client, mock_openai):
    loc = {"uri": "file:///test.py", "range": _RANGE}
    _set_mock_json(mock_openai, {"locations": [loc]})
    r = client.post("/v1/lsp/references", json={**_LSP_BODY, "position": _POS})
    assert r.status_code == 200
    assert len(r.json()["locations"]) == 1


# ====== LSP /v1/lsp/hover ======

def test_lsp_hover_returns_contents(client, mock_openai):
    _set_mock_json(mock_openai, {"contents": "## foo\n\nA simple function."})
    r = client.post("/v1/lsp/hover", json={**_LSP_BODY, "position": _POS})
    assert r.status_code == 200
    body = r.json()
    assert body["contents"] == "## foo\n\nA simple function."


def test_lsp_hover_invalid_json_falls_back_to_empty(client, mock_openai):
    mock_openai.return_value.choices[0].message.content = "not json at all"
    r = client.post("/v1/lsp/hover", json={**_LSP_BODY, "position": _POS})
    assert r.status_code == 200
    assert r.json()["contents"] == ""


# ====== LSP /v1/lsp/completion ======

def test_lsp_completion_returns_items(client, mock_openai):
    items = [{"label": "foo", "kind": 3, "detail": "def foo()", "documentation": None}]
    _set_mock_json(mock_openai, {"items": items})
    r = client.post("/v1/lsp/completion", json={**_LSP_BODY, "position": _POS})
    assert r.status_code == 200
    body = r.json()
    assert len(body["items"]) == 1
    assert body["items"][0]["label"] == "foo"


# ====== LSP /v1/lsp/document-symbols ======

def test_lsp_document_symbols_returns_symbols(client, mock_openai):
    sym = {"name": "foo", "kind": "function", "range": _RANGE, "selection_range": _RANGE}
    _set_mock_json(mock_openai, {"symbols": [sym]})
    r = client.post("/v1/lsp/document-symbols", json=_LSP_BODY)
    assert r.status_code == 200
    assert r.json()["symbols"][0]["name"] == "foo"


# ====== LSP /v1/lsp/workspace-symbols ======

def test_lsp_workspace_symbols_returns_symbols(client, mock_openai):
    sym = {"name": "foo", "kind": "function", "location": {"uri": "file:///test.py", "range": _RANGE}}
    _set_mock_json(mock_openai, {"symbols": [sym]})
    r = client.post("/v1/lsp/workspace-symbols", json={"session_id": "lsp-sess", "query": "foo"})
    assert r.status_code == 200
    assert r.json()["symbols"][0]["name"] == "foo"


# ====== LSP /v1/lsp/document-highlights ======

def test_lsp_document_highlights_returns_highlights(client, mock_openai):
    _set_mock_json(mock_openai, {"highlights": [{"range": _RANGE, "kind": 2}]})
    r = client.post("/v1/lsp/document-highlights", json={**_LSP_BODY, "position": _POS})
    assert r.status_code == 200
    assert r.json()["highlights"][0]["kind"] == 2


# ====== LSP /v1/lsp/signature-help ======

def test_lsp_signature_help_returns_signatures(client, mock_openai):
    sig = {"label": "foo(x: int)", "parameters": [{"label": "x: int"}]}
    _set_mock_json(mock_openai, {"signatures": [sig], "active_signature": 0, "active_parameter": 0})
    r = client.post("/v1/lsp/signature-help", json={**_LSP_BODY, "position": _POS})
    assert r.status_code == 200
    body = r.json()
    assert body["signatures"][0]["label"] == "foo(x: int)"
    assert body["active_signature"] == 0


# ====== LSP /v1/lsp/rename ======

def test_lsp_rename_returns_changes(client, mock_openai):
    edits = [{"range": _RANGE, "new_text": "bar"}]
    _set_mock_json(mock_openai, {"changes": {"file:///test.py": edits}})
    r = client.post("/v1/lsp/rename", json={**_LSP_BODY, "position": _POS, "new_name": "bar"})
    assert r.status_code == 200
    changes = r.json()["changes"]
    assert "file:///test.py" in changes
    assert changes["file:///test.py"][0]["new_text"] == "bar"


# ====== LSP /v1/lsp/call-hierarchy ======

def test_lsp_call_hierarchy_returns_items(client, mock_openai):
    item = {"name": "foo", "kind": "function", "uri": "file:///test.py", "range": _RANGE}
    _set_mock_json(mock_openai, {"items": [item]})
    r = client.post("/v1/lsp/call-hierarchy", json={**_LSP_BODY, "position": _POS})
    assert r.status_code == 200
    assert r.json()["items"][0]["name"] == "foo"


# ====== LSP /v1/lsp/diagnostics ======

def test_lsp_diagnostics_returns_diagnostics(client, mock_openai):
    diag = {"range": _RANGE, "severity": 1, "message": "Undefined name 'x'.", "source": "pyrefly"}
    _set_mock_json(mock_openai, {"diagnostics": [diag]})
    r = client.post("/v1/lsp/diagnostics", json=_LSP_BODY)
    assert r.status_code == 200
    body = r.json()
    assert body["diagnostics"][0]["severity"] == 1
    assert "Undefined" in body["diagnostics"][0]["message"]


# ====== LSP /v1/lsp/semantic-tokens ======

def test_lsp_semantic_tokens_returns_tokens(client, mock_openai):
    token = {"line": 0, "start_char": 0, "length": 3, "token_type": "keyword", "modifiers": []}
    _set_mock_json(mock_openai, {"tokens": [token]})
    r = client.post("/v1/lsp/semantic-tokens", json=_LSP_BODY)
    assert r.status_code == 200
    body = r.json()
    assert body["tokens"][0]["token_type"] == "keyword"


# ====== LSP /v1/lsp/inlay-hints ======

def test_lsp_inlay_hints_returns_hints(client, mock_openai):
    hint = {"position": _POS, "label": "x:", "kind": "parameter"}
    _set_mock_json(mock_openai, {"hints": [hint]})
    r = client.post("/v1/lsp/inlay-hints", json={**_LSP_BODY, "range": _RANGE})
    assert r.status_code == 200
    body = r.json()
    assert body["hints"][0]["label"] == "x:"


# ====== LSP /v1/lsp/implementation ======

def test_lsp_implementation_returns_locations(client, mock_openai):
    loc = {"uri": "file:///impl.py", "range": _RANGE}
    _set_mock_json(mock_openai, {"locations": [loc]})
    r = client.post("/v1/lsp/implementation", json={**_LSP_BODY, "position": _POS})
    assert r.status_code == 200
    assert r.json()["locations"][0]["uri"] == "file:///impl.py"


# ====== LSP integrity & 403 ======

def test_lsp_integrity_decreases_across_calls(client, mock_openai):
    _set_mock_json(mock_openai, {"contents": "## foo"})
    body = {**_LSP_BODY, "position": _POS}
    r1 = client.post("/v1/lsp/hover", json=body)
    r2 = client.post("/v1/lsp/hover", json=body)
    assert r1.json()["integrity"] > r2.json()["integrity"]


def test_lsp_collapsed_session_returns_403(client):
    main.SESSIONS["lsp-dead"] = main.AuraState("lsp-dead")
    main.SESSIONS["lsp-dead"].integrity = 0.0
    main.SESSIONS["lsp-dead"].status = "COLLAPSED"
    r = client.post("/v1/lsp/hover", json={
        "session_id": "lsp-dead",
        "uri": "file:///test.py",
        "content": "x = 1",
        "position": _POS,
    })
    assert r.status_code == 403


def test_lsp_workspace_symbols_collapsed_returns_403(client):
    main.SESSIONS["ws-dead"] = main.AuraState("ws-dead")
    main.SESSIONS["ws-dead"].integrity = 0.0
    main.SESSIONS["ws-dead"].status = "COLLAPSED"
    r = client.post("/v1/lsp/workspace-symbols", json={"session_id": "ws-dead", "query": "foo"})
    assert r.status_code == 403
