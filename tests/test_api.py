"""Contrat HTTP du MCP autonome, y compris les echecs et les reprises."""

import json

import httpx
import pytest

from spavik_mcp import __version__
from spavik_mcp.api import ApiError, ApiSpavik, DataError, model_path
from spavik_mcp.data import normaliser


def test_mutation_retry_keeps_body_identity_and_idempotency_key():
    calls = []
    def reply(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ReadTimeout("response lost", request=request)
        return httpx.Response(200, json={"predictions": []}, headers={
            "x-spavik-request-id": "req_fixture", "x-spavik-predictions-remaining": "97",
        })
    with httpx.Client(transport=httpx.MockTransport(reply), headers={"X-Spavik-Api-Key": "fixture"}) as http:
        api = ApiSpavik(http, sleep=lambda _: None)
        response = api.post("/v1/models/mdl_fixture/predict", body={"rows": [{"x": 2}]}, idempotent=True)
        api.post("/v1/models/mdl_fixture/predict", body={"rows": [{"x": 2}]}, idempotent=True)
    assert response.request_id == "req_fixture" and response.predictions_remaining == 97
    assert calls[0].content == calls[1].content
    assert calls[0].headers["Idempotency-Key"] == calls[1].headers["Idempotency-Key"]
    assert calls[2].headers["Idempotency-Key"] != calls[1].headers["Idempotency-Key"]
    for request in calls:
        assert request.headers["X-Spavik-Client-Name"] == "spavik-mcp"
        assert request.headers["X-Spavik-Client-Version"] == __version__
        assert request.headers["User-Agent"] == f"spavik-mcp/{__version__}"
        assert request.headers["X-Spavik-Api-Key"] == "fixture"


@pytest.mark.parametrize("status", [400, 401, 403, 409, 422])
def test_api_refusals_are_not_retried(status):
    calls = []
    def reply(request):
        calls.append(request)
        return httpx.Response(status, json={"message": "FIXTURE_REFUSED", "messageDetail": "Refused"},
                              headers={"x-spavik-request-id": "req_refused"})
    with httpx.Client(transport=httpx.MockTransport(reply)) as http:
        with pytest.raises(ApiError) as caught:
            ApiSpavik(http, sleep=lambda _: None).post("/v1/models", idempotent=True)
    assert len(calls) == 1
    assert caught.value.status == status and caught.value.code == "FIXTURE_REFUSED"
    assert caught.value.request_id == "req_refused"


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_retry_budget_is_bounded(status):
    calls = []
    def reply(request):
        calls.append(request)
        return httpx.Response(status, json={"message": "UNAVAILABLE"})
    with httpx.Client(transport=httpx.MockTransport(reply)) as http:
        with pytest.raises(ApiError):
            ApiSpavik(http, sleep=lambda _: None).get("/v1/usage")
    assert len(calls) == 3


def test_unprotected_post_is_not_retried():
    calls = []
    def reply(request):
        calls.append(request)
        return httpx.Response(503, json={"message": "UNAVAILABLE"})
    with httpx.Client(transport=httpx.MockTransport(reply)) as http:
        with pytest.raises(ApiError):
            ApiSpavik(http, sleep=lambda _: None).post("/v1/models")
    assert len(calls) == 1


def test_redirect_is_not_followed_with_the_api_key():
    calls = []
    def reply(request):
        calls.append(request)
        return httpx.Response(307, headers={"location": "https://another-host.test"})
    with httpx.Client(transport=httpx.MockTransport(reply), follow_redirects=True,
                      headers={"X-Spavik-Api-Key": "fixture"}) as http:
        with pytest.raises(ApiError):
            ApiSpavik(http).get("/v1/usage")
    assert len(calls) == 1


def test_malformed_response_is_an_error_with_request_id():
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(
        200, text="<html>internal details</html>", headers={"x-spavik-request-id": "req_bad"},
    ))) as http:
        with pytest.raises(ApiError, match="non-JSON") as caught:
            ApiSpavik(http).get("/v1/usage")
    assert caught.value.request_id == "req_bad"
    assert "internal details" not in str(caught.value)


def test_pagination_honours_has_more_on_short_pages():
    offsets = []
    def reply(request):
        offset = int(request.url.params["offset"])
        offsets.append(offset)
        assert request.url.params["status"] == "archived"
        return httpx.Response(200, json={"data": [{"id": f"mdl_{offset}"}],
                                        "pagination": {"has_more": offset == 0}})
    with httpx.Client(transport=httpx.MockTransport(reply)) as http:
        api = ApiSpavik(http)
        first = api.models_page(status="archived")
        assert offsets == [0]  # Pas de lecture implicite des pages suivantes.
        assert first["pagination"]["has_more"] is True
        second = api.models_page(status="archived", offset=first["pagination"]["next_offset"])
    assert offsets == [0, 1]
    assert first["data"][0]["id"] == "mdl_0" and second["data"][0]["id"] == "mdl_1"
    assert second["pagination"]["has_more"] is False
    assert second["pagination"]["next_offset"] is None


@pytest.mark.parametrize("count,pagination,has_more,next_offset", [
    (2, {"total": 5}, True, 4),
    (2, {"total": 4}, False, None),
    (2, {}, True, 4),  # Page pleine sans total : la suite reste a verifier.
    (1, {}, False, None),
    (0, {"has_more": True}, False, None),  # Ne jamais boucler sans avancer.
])
def test_model_page_continuation(count, pagination, has_more, next_offset):
    def reply(request):
        assert dict(request.url.params) == {"limit": "2", "offset": "2"}
        return httpx.Response(200, json={"data": [{"id": str(i)} for i in range(count)],
                                        "pagination": pagination})
    with httpx.Client(transport=httpx.MockTransport(reply)) as http:
        page = ApiSpavik(http).models_page(limit=2, offset=2)
    assert page["pagination"]["returned"] == count
    assert page["pagination"]["has_more"] is has_more
    assert page["pagination"]["next_offset"] == next_offset


def test_empty_success_and_unknown_balance_are_preserved():
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(204))) as http:
        response = ApiSpavik(http).post("/v1/models/mdl_fixture/archive")
    assert response.data is None and response.predictions_remaining is None


@pytest.mark.parametrize("text", ["/tmp/private.csv", '[{"x":NaN}]', "x,x\n1,2", "x\n1,2", "{invalid}"])
def test_invalid_embedded_data_is_rejected(text):
    with pytest.raises(DataError):
        normaliser(text)


def test_outcome_features_stay_nested_and_csv_is_parsed_in_memory():
    rows = [{"features": {"x": 1}, "actual": 2}]
    assert normaliser(json.dumps(rows)) == rows
    assert normaliser("x;y\n1;2\n3;4") == [{"x": 1, "y": 2}, {"x": 3, "y": 4}]
    assert normaliser("code,n,x,y,z\n007,0,1_000,nan,-0.5\n") == [
        {"code": "007", "n": 0, "x": "1_000", "y": "nan", "z": -0.5}]


def test_model_id_cannot_change_the_route():
    assert model_path("mdl/a?x=1", "predict") == "/v1/models/mdl%2Fa%3Fx%3D1/predict"
    with pytest.raises(DataError):
        model_path("..")


@pytest.mark.parametrize('code', ['REQUEST_INTERRUPTED', 'IDEMPOTENCY_RESPONSE_UNAVAILABLE'])
def test_uncertain_mutation_is_not_replayed(code):
    calls, waits = [], []
    def handle(request):
        calls.append(request)
        return httpx.Response(503, json={'message': code},
                              headers={'X-Spavik-Request-Id': 'req_current', 'Retry-After': '0'})
    with httpx.Client(transport=httpx.MockTransport(handle)) as transport:
        api = ApiSpavik(transport, base_url='https://fixture.test', sleep=waits.append)
        with pytest.raises(ApiError) as exc:
            api.post('/v1/models', body={'target': 'y', 'data': []}, idempotent=True)
    assert exc.value.code == code and exc.value.request_id == 'req_current'
    assert len(calls) == 1 and waits == []


def test_retry_after_for_request_in_progress_preserves_key_and_payload():
    calls, waits = [], []
    def handle(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(409, json={'message': 'REQUEST_IN_PROGRESS'}, headers={'Retry-After': '3'})
        return httpx.Response(200, json={'engine': 'presage-2', 'version': 7},
                              headers={'X-Spavik-Request-Id': 'req_new', 'X-Spavik-Model-Version': 'presage-2'})
    with httpx.Client(transport=httpx.MockTransport(handle)) as transport:
        api = ApiSpavik(transport, base_url='https://fixture.test', sleep=waits.append)
        response = api.post('/v1/models/mdl_test/predict', body={'rows': [{'x': 1}]}, idempotent=True)
    assert waits == [3] and len(calls) == 2
    assert calls[0].content == calls[1].content
    assert calls[0].headers['Idempotency-Key'] == calls[1].headers['Idempotency-Key']
    assert response.engine == 'presage-2' and response.data['version'] == 7
    assert response.request_id == 'req_new'


def test_generated_key_survives_exhausted_network_failure():
    calls = []

    def lose(request):
        calls.append(request)
        raise httpx.ReadTimeout('lost response', request=request)

    with httpx.Client(transport=httpx.MockTransport(lose)) as http:
        with pytest.raises(ApiError) as caught:
            ApiSpavik(http, sleep=lambda _: None).post('/v1/models', idempotent=True, body={'target': 'y'})
    assert len(calls) == 3
    assert caught.value.idempotency_key
    assert {r.headers['Idempotency-Key'] for r in calls} == {caught.value.idempotency_key}
    assert caught.value.retryable and caught.value.outcome_unknown


def test_invalid_success_response_retains_correlation_and_uncertainty():
    def reply(request):
        return httpx.Response(200, text='not json', headers={'X-Spavik-Request-Id': 'req_completed'})

    with httpx.Client(transport=httpx.MockTransport(reply)) as http:
        with pytest.raises(ApiError) as caught:
            ApiSpavik(http).post('/v1/models', idempotent=True, idempotency_key='original')
    assert caught.value.idempotency_key == 'original'
    assert caught.value.request_id == 'req_completed'
    assert caught.value.code == 'INVALID_API_RESPONSE'
    assert caught.value.outcome_unknown is True
    assert caught.value.retryable is False


def test_model_deletion_retries_without_idempotency_key():
    calls = []
    def reply(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(503, json={"message": "ENGINE_UNAVAILABLE",
                                             "messageDetail": "Purge not confirmed."})
        return httpx.Response(204)
    with httpx.Client(transport=httpx.MockTransport(reply)) as http:
        response = ApiSpavik(http, sleep=lambda _: None).delete("/v1/models/mdl_fixture")
    assert [r.method for r in calls] == ["DELETE", "DELETE"]
    assert response.data is None and response.idempotency_key is None
    assert all("Idempotency-Key" not in r.headers for r in calls)


def test_only_model_deletion_is_replayed():
    from spavik_mcp.retry import replay_safe
    assert replay_safe("DELETE", "/v1/models/mdl_fixture", False) is True
    assert replay_safe("DELETE", "/v1/models/mdl_fixture/versions/1", False) is False
    assert replay_safe("DELETE", "/v1/auth/me", False) is False


@pytest.mark.parametrize("action", ["archive", "restore"])
def test_state_changes_retry_without_idempotency_key(action):
    calls = []
    def reply(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ReadTimeout("response lost", request=request)
        return httpx.Response(200, json={"id": "mdl_fixture"})
    with httpx.Client(transport=httpx.MockTransport(reply)) as http:
        response = ApiSpavik(http, sleep=lambda _: None).post(f"/v1/models/mdl_fixture/{action}")
    assert len(calls) == 2 and response.idempotency_key is None
    assert all("Idempotency-Key" not in r.headers for r in calls)
