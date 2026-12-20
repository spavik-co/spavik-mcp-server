"""X-Spavik-Api-Key et Authorization Bearer traversent le MCP tels quels ; seule l'API decide de l'acces."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from starlette.testclient import TestClient

from spavik_mcp import relais
from spavik_mcp.http import creer_app
from spavik_mcp import __version__

HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture
def upstream(monkeypatch):
    calls, transports = [], []
    client_class = httpx.Client

    def handle(request):
        calls.append(request)
        assert request.headers["X-Spavik-Client-Name"] == "spavik-mcp"
        assert request.headers["X-Spavik-Client-Version"] == __version__
        header_key = request.headers.get("X-Spavik-Api-Key")
        bearer = request.headers.get("Authorization", "")[7:] or None
        if header_key and bearer and header_key != bearer:
            return httpx.Response(400, json={"message": "API_KEY_CONFLICT", "messageDetail": "Two different keys"})
        api_key = header_key or bearer
        if api_key == "denied":
            return httpx.Response(403, json={"message": "API_KEY_INVALID", "messageDetail": "Refused by API"})
        if not api_key:
            return httpx.Response(401, json={"message": "API_KEY_INVALID", "messageDetail": "Missing at API"})
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [], "pagination": {"total": 0}})
        return httpx.Response(200, json={"plan": api_key, "predictions_remaining": 100})

    def factory(**kwargs):
        client = client_class(transport=httpx.MockTransport(handle), **kwargs)
        transports.append(client)
        return client

    monkeypatch.setattr(relais, "httpx", SimpleNamespace(Client=factory))
    monkeypatch.setenv("SPAVIK_API_KEY", "environment-must-not-leak")
    return calls, transports


def call(client, method, params=None, authorization=None, api_key=None, path="/mcp"):
    headers = dict(HEADERS)
    if authorization is not None:
        headers["Authorization"] = authorization
    if api_key is not None:
        headers["X-Spavik-Api-Key"] = api_key
    return client.post(path, headers=headers, json={
        "jsonrpc": "2.0", "id": 1, "method": method, "params": params or {},
    })


def test_discovery_is_public_and_does_not_call_api(upstream):
    calls, transports = upstream
    with TestClient(creer_app(), base_url="http://localhost") as client:
        r = call(client, "initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"},
        })
        assert r.status_code == 200
        initialized = r.json()["result"]
        assert "Spavik" in initialized["instructions"]
        assert len(initialized["instructions"]) <= 4096
        assert initialized["serverInfo"]["version"] == __version__
        assert "mcp-session-id" not in r.headers
        r = call(client, "tools/list")
        assert len(r.json()["result"]["tools"]) == 13
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["version"] == initialized["serverInfo"]["version"]
    assert calls == [] and transports == []


@pytest.mark.parametrize('protocol', ['2025-06-18', '2026-07-28'])
@pytest.mark.parametrize('key', ['fixture', 'denied'])
def test_http_preserves_structured_success_and_errors(upstream, protocol, key):
    params = {'name': 'account_usage', 'arguments': {}}
    if protocol == '2026-07-28':
        params['_meta'] = {'io.modelcontextprotocol/protocolVersion': protocol,
                           'io.modelcontextprotocol/clientCapabilities': {}}
    headers = {**HEADERS, 'MCP-Protocol-Version': protocol, 'Mcp-Method': 'tools/call',
               'Mcp-Name': 'account_usage', 'X-Spavik-Api-Key': key}
    with TestClient(creer_app(), base_url='http://localhost') as client:
        response = client.post('/mcp', headers=headers,
                               json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': params})
    assert response.status_code == 200
    result = response.json()['result']
    structured = result['structuredContent']
    assert result['content'][0]['type'] == 'text'
    if key == 'denied':
        assert result['isError'] is True
        assert structured['data'] is None
        assert structured['error']['code'] == 'API_KEY_INVALID'
        assert structured['error']['retryable'] is False
    else:
        assert result.get('isError', False) is False
        assert structured['error'] is None
        assert structured['data']['plan'] == 'fixture'


@pytest.mark.parametrize("key", ["sk-spv-first", "sk-spv-admin-fixture", "opaque", "denied", "", None])
def test_tool_relays_exact_header_and_api_refusal(upstream, key):
    calls, transports = upstream
    with TestClient(creer_app(), base_url="http://localhost") as client:
        r = call(client, "tools/call", {"name": "account_usage", "arguments": {}}, api_key=key)
    assert r.status_code == 200
    assert r.json()["result"].get("isError", False) == (not key or key == "denied")
    assert len(calls) == 1  # aucune verification prealable de la cle
    assert calls[0].url.path == "/v1/usage"
    assert calls[0].headers.get("X-Spavik-Api-Key") == key
    assert len(transports) == 1 and transports[0].is_closed


def test_no_client_or_credential_reused_between_requests(upstream):
    calls, transports = upstream
    keys = ["first", "second", "first", None]
    with TestClient(creer_app(), base_url="http://localhost") as client:
        for key in keys:
            call(client, "tools/call", {"name": "account_usage", "arguments": {}}, api_key=key)
    assert [r.headers.get("X-Spavik-Api-Key") for r in calls] == keys
    assert len(transports) == 4 and all(t.is_closed for t in transports)


async def test_concurrent_requests_are_isolated_and_cleaned(upstream):
    calls, transports = upstream
    contexts = []
    ready = asyncio.Event()

    async def app(scope, receive, send):
        context = relais.requete_courante.get()
        contexts.append(context)
        if len(contexts) == 2:
            ready.set()
        await ready.wait()
        # Comme les outils synchrones, executer depuis un thread avec le contexte copie.
        result = await asyncio.to_thread(lambda: relais.client_for_request().usage())
        assert result["plan"] == scope["headers"][0][1].decode()
        if scope.get("fail"):
            raise RuntimeError("tool failed")

    middleware = relais.RelaisCredentials(app)
    results = await asyncio.gather(*[
        middleware({"type": "http", "headers": [(b"X-Spavik-Api-Key", b"sk-spv-first")] if i == 0 else [(b"x-spavik-api-key", b"sk-spv-second")], "fail": i == 1}, None, None)
        for i in range(2)
    ], return_exceptions=True)
    assert results[0] is None and isinstance(results[1], RuntimeError)
    assert len(calls) == 2 and all(t.is_closed for t in transports)
    assert all(c.api_key is None and c._client is None and c._transport is None for c in contexts)
    assert relais.requete_courante.get() is None


def test_host_and_origin_guards_remain(upstream):
    with TestClient(creer_app(), base_url="http://unexpected.test") as client:
        assert call(client, "tools/list").status_code == 421
    with TestClient(creer_app(), base_url="http://localhost") as client:
        r = client.post("/mcp", headers={**HEADERS, "Origin": "https://unexpected.test"},
                        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert r.status_code == 403
    assert upstream[0] == []


@pytest.mark.parametrize("key", ["resource-user", None])
def test_resources_relay_credentials_too(upstream, key):
    calls, transports = upstream
    with TestClient(creer_app(), base_url="http://localhost") as client:
        r = call(client, "resources/read", {"uri": "spavik://models"}, api_key=key)
    body = r.json()
    if key is None:
        assert "error" in body and "Authentication refused" in body["error"]["message"]
    else:
        assert "result" in body
    assert len(calls) == 1 and calls[0].url.path == "/v1/models"
    assert calls[0].headers.get("X-Spavik-Api-Key") == key
    assert all(t.is_closed for t in transports)


async def test_client_is_reused_only_within_one_request(upstream):
    contexts = []
    async def app(scope, receive, send):
        contexts.append(relais.requete_courante.get())
        first = relais.client_for_request()
        assert relais.client_for_request() is first
        first.usage()
        first.usage()
    await relais.RelaisCredentials(app)({"type": "http", "headers": [(b"x-spavik-api-key", b"user")]}, None, None)
    calls, transports = upstream
    assert len(calls) == 2 and len(transports) == 1 and transports[0].is_closed
    assert contexts[0]._client is None


@pytest.mark.parametrize("method,params", [
    ("tools/call", {"name": "account_usage", "arguments": {}}),
    ("resources/read", {"uri": "spavik://models"}),
])
@pytest.mark.parametrize("authorization", ["Bearer sk-spv-fixture", "bearer sk-spv-fixture", "Bearer jwt.fixture"])
@pytest.mark.parametrize("key", ["sk-spv-fixture", None])
def test_bearer_is_relayed_unchanged(upstream, method, params, authorization, key):
    calls, transports = upstream
    with TestClient(creer_app(), base_url="http://localhost") as client:
        response = call(client, method, params, authorization=authorization, api_key=key)
    body = response.json()
    conflict = key is not None and authorization[7:] != key
    if method == "tools/call":
        assert body["result"].get("isError", False) == conflict
    else:
        assert ("error" in body) == conflict
    assert len(calls) == 1  # le MCP ne trie pas cle et session : l'API decide
    assert calls[0].headers.get("Authorization") == authorization
    assert calls[0].headers.get("X-Spavik-Api-Key") == key
    assert transports[0].is_closed


@pytest.mark.parametrize("authorization", ["Basic opaque", "Token sk-spv-fixture", "Bearer"])
def test_other_authorization_schemes_are_not_forwarded(upstream, authorization):
    calls, _ = upstream
    with TestClient(creer_app(), base_url="http://localhost") as client:
        result = call(client, "tools/call", {"name": "account_usage", "arguments": {}},
                      authorization=authorization).json()["result"]
    assert result["isError"] is True
    assert len(calls) == 1 and "Authorization" not in calls[0].headers


def test_conflicting_keys_return_the_api_refusal(upstream):
    calls, _ = upstream
    with TestClient(creer_app(), base_url="http://localhost") as client:
        result = call(client, "tools/call", {"name": "account_usage", "arguments": {}},
                      authorization="Bearer sk-spv-first", api_key="sk-spv-second").json()["result"]
    assert result["isError"] is True
    assert result["structuredContent"]["error"]["code"] == "API_KEY_CONFLICT"
    assert "only one" in result["content"][0]["text"]
    assert len(calls) == 1


def test_bearer_with_unsendable_characters_is_refused_locally(upstream):
    async def app(scope, receive, send):
        from spavik_mcp.api import ApiError
        with pytest.raises(ApiError) as error:
            relais.client_for_request().usage()
        assert error.value.code == "API_KEY_INVALID"

    asyncio.run(relais.RelaisCredentials(app)(
        {"type": "http", "headers": [(b"authorization", "Bearer sk-spv-cl\u00e9".encode("latin-1"))]}, None, None))
    assert upstream[0] == []


def test_no_credential_carries_over_between_requests(upstream):
    calls, transports = upstream
    with TestClient(creer_app(), base_url="http://localhost") as client:
        for authorization, key in [(None, "sk-spv-first"), ("Bearer sk-spv-second", None), (None, None)]:
            call(client, "tools/call", {"name": "account_usage", "arguments": {}}, authorization, key)
    assert [(r.headers.get("Authorization"), r.headers.get("X-Spavik-Api-Key")) for r in calls] == [
        (None, "sk-spv-first"), ("Bearer sk-spv-second", None), (None, None),
    ]
    assert len(transports) == 3 and all(t.is_closed for t in transports)


def test_incoming_identity_headers_do_not_replace_server_identity(upstream):
    with TestClient(creer_app(), base_url="http://localhost") as client:
        response = client.post("/mcp", headers={
            **HEADERS, "X-Spavik-Api-Key": "fixture",
            "User-Agent": "mon-agent/1.0",
            "X-Spavik-Client-Name": "spavik-sdk-python", "X-Spavik-Client-Version": "spoofed",
        }, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                 "params": {"name": "account_usage", "arguments": {}}})
    assert not response.json()["result"].get("isError", False)
    assert len(upstream[0]) == 1
    assert upstream[0][0].headers["User-Agent"] == "mon-agent/1.0"


def test_preparation_guide_and_prompt_are_public_without_api_calls(upstream):
    with TestClient(creer_app(), base_url="http://localhost") as client:
        resources = call(client, "resources/list").json()["result"]["resources"]
        assert any(r["uri"] == "spavik://preparation" for r in resources)
        guide = call(client, "resources/read", {"uri": "spavik://preparation"}).json()["result"]
        assert "prediction cutoff" in guide["contents"][0]["text"]
        prompts = call(client, "prompts/list").json()["result"]["prompts"]
        assert any(p["name"] == "prepare_data" for p in prompts)
        prompt = call(client, "prompts/get", {
            "name": "prepare_data",
            "arguments": {"objective": "Predict electricity consumption",
                          "sources_description": "Meter API and building database"},
        }).json()["result"]
        text = prompt["messages"][0]["content"]["text"]
        assert "Meter API and building database" in text
        assert "spavik://preparation" in text
    assert upstream == ([], [])


async def test_user_agent_fallback_and_request_isolation(upstream):
    async def app(scope, receive, send):
        relais.client_for_request().usage()

    middleware = relais.RelaisCredentials(app)
    for agent in (b"mon-agent/1.0", None, b"another-agent/2.0"):
        headers = [(b"x-spavik-api-key", b"fixture"), (b"x-forwarded-for", b"192.0.2.1")]
        if agent is not None:
            headers.append((b"User-Agent", agent))
        await middleware({"type": "http", "headers": headers}, None, None)
    calls, _ = upstream
    assert [r.headers["User-Agent"] for r in calls] == [
        "mon-agent/1.0", f"spavik-mcp/{__version__}", "another-agent/2.0",
    ]
    assert all("X-API-Key" not in r.headers and "X-Forwarded-For" not in r.headers for r in calls)


async def test_legacy_key_header_is_not_forwarded(upstream):
    async def app(scope, receive, send):
        from spavik_mcp.api import ApiError
        with pytest.raises(ApiError) as error:
            relais.client_for_request().usage()
        assert error.value.status == 401

    await relais.RelaisCredentials(app)(
        {"type": "http", "headers": [(b"x-api-key", b"legacy-key")]}, None, None,
    )
    assert "X-Spavik-Api-Key" not in upstream[0][0].headers
    assert "X-API-Key" not in upstream[0][0].headers


@pytest.mark.parametrize("path", ["/mcp", "/"])
def test_mcp_endpoint_and_legacy_root_alias(upstream, path):
    with TestClient(creer_app(), base_url="http://localhost") as client:
        r = call(client, "tools/list", path=path)
    assert r.status_code == 200
    assert len(r.json()["result"]["tools"]) == 13


def test_root_path_configuration_still_works(upstream, monkeypatch):
    monkeypatch.setenv("SPAVIK_MCP_PATH", "/")
    with TestClient(creer_app(), base_url="http://localhost") as client:
        assert call(client, "tools/list", path="/").status_code == 200
        assert client.get("/health").json()["status"] == "ok"
