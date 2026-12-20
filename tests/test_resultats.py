"""Contrats MCP structures et reprises entre deux appels distincts du client."""

import json
from pathlib import Path
import tomllib

import httpx
from jsonschema import Draft202012Validator
from mcp.client.client import Client
import pytest

from api_simulee import CLE
from spavik_mcp import __version__, serveur
from spavik_mcp.api import ApiSpavik


async def invoke(tool_name, **arguments):
    async with Client(serveur.mcp) as client:
        return await client.call_tool(tool_name, arguments)


async def test_all_tools_publish_and_return_valid_structured_results(api, churn_csv):
    async with Client(serveur.mcp) as client:
        schemas = {t.name: t.output_schema for t in (await client.list_tools()).tools}
        seen = set()

        async def checked(name, **arguments):
            result = await client.call_tool(name, arguments)
            assert not result.is_error, result
            payload = result.structured_content
            Draft202012Validator(schemas[name]).validate(payload)
            assert payload['error'] is None
            assert isinstance(payload['data'], dict)
            assert json.loads(result.content[0].text.split('\n', 1)[1]) == payload['data']
            assert 'result' not in payload
            seen.add(name)
            return payload

        await checked('evaluate_data', data=churn_csv, target='churn')
        trained = await checked('train_model', data=churn_csv, target='churn', idempotency_key='train-original')
        model_id = trained['data']['model_id']
        assert trained['idempotency_key'] == 'train-original'
        predicted = await checked('predict', model_id=model_id, rows=[{'seats': 12}], idempotency_key='predict-original')
        assert predicted['data']['version'] == 1
        assert predicted['predictions_remaining'] == 99 and predicted['cost'] is None
        await checked('backtest_forecast', data=churn_csv, target='churn', horizon=1)
        await checked('forecast', data=churn_csv, target='churn', horizon=1, idempotency_key='forecast-original')
        await checked('submit_outcomes', model_id=model_id,
                      outcomes=[{'features': {'seats': 12}, 'actual': 1}], idempotency_key='outcomes-original')
        await checked('refresh_model', model_id=model_id, idempotency_key='refresh-original')
        empty = await checked('refresh_model', model_id=model_id)
        assert empty['data']['no_pending_outcomes'] is True
        assert empty['data']['outcomes_applied'] == 0
        await checked('model_performance', model_id=model_id)
        await checked('account_usage')
        await checked('list_models')
        await checked('archive_model', model_id=model_id)
        await checked('restore_model', model_id=model_id)
        await checked('delete_model', model_id=model_id)
        assert seen == set(schemas)
        keys = {r.headers['Idempotency-Key'] for r in api.appels if 'Idempotency-Key' in r.headers}
        assert {f'{name}-original' for name in ('train', 'predict', 'forecast', 'outcomes', 'refresh')} <= keys
        etats = [r for r in api.appels if r.url.path.endswith(('/archive', '/restore'))]
        assert etats and all('Idempotency-Key' not in r.headers for r in etats)
        assert all('idempotency_key' not in json.loads(r.content) for r in api.appels if r.content)


@pytest.mark.parametrize('operation', ['train_model', 'predict'])
async def test_lost_responses_can_be_recovered_without_second_effect(api, monkeypatch, churn_csv, operation):
    if operation == 'train_model':
        path, arguments = '/v1/models', {'data': churn_csv, 'target': 'churn'}
    else:
        trained = await invoke('train_model', data=churn_csv, target='churn')
        model_id = trained.structured_content['data']['model_id']
        path, arguments = f'/v1/models/{model_id}/predict', {'model_id': model_id, 'rows': [{'seats': 12}]}
    losses = 3

    def lose_after_execution(request):
        nonlocal losses
        response = api(request)  # L'effet metier et la sauvegarde ont deja eu lieu.
        if request.method == 'POST' and request.url.path == path and losses:
            losses -= 1
            raise httpx.ReadTimeout('response lost after execution', request=request)
        return response

    with httpx.Client(transport=httpx.MockTransport(lose_after_execution), headers={'X-Spavik-Api-Key': CLE}) as http:
        monkeypatch.setattr(serveur.boite, '_client', ApiSpavik(http, sleep=lambda _: None))
        result = await invoke(operation, **arguments, idempotency_key='persisted-before-call')
        assert result.is_error
        error = result.structured_content
        assert error['idempotency_key'] == 'persisted-before-call'
        assert error['error']['code'] == 'TRANSPORT_ERROR'
        assert error['error']['outcome_unknown'] is True
        assert error['error']['retryable'] is True
        assert len(api.modeles) == 1
        balance = api.solde
        recovered = await invoke(operation, **arguments, idempotency_key='persisted-before-call')
        assert not recovered.is_error
        assert recovered.structured_content['idempotent_replay'] is True
        assert recovered.structured_content['idempotency_key'] == 'persisted-before-call'
        assert len(api.modeles) == 1 and api.solde == balance
        assert balance == (99 if operation == 'predict' else 100)


async def test_same_key_with_changed_input_is_rejected_without_training_again(api, churn_csv):
    await invoke('train_model', data=churn_csv, target='churn', name='original', idempotency_key='persisted')
    result = await invoke('train_model', data=churn_csv, target='churn', name='changed', idempotency_key='persisted')
    assert result.is_error
    assert result.structured_content['error']['code'] == 'IDEMPOTENCY_KEY_REUSED'
    assert result.structured_content['error']['retryable'] is False
    assert result.structured_content['idempotency_key'] == 'persisted'
    assert len(api.modeles) == 1


@pytest.mark.parametrize('key', ['null', '[]', '{}', '"literal"', 'a' * 255, None])
async def test_keys_are_opaque_strings_not_json(api, churn_csv, key):
    result = await invoke('train_model', data=churn_csv, target='churn', idempotency_key=key)
    assert not result.is_error
    actual_key = api.appels[-1].headers['Idempotency-Key']
    assert actual_key == (key if key is not None else result.structured_content['idempotency_key'])
    assert actual_key


@pytest.mark.parametrize('key', ['', ' ', 'a b', 'x\r\nInjected:1', 'é', 'a' * 256, 42])
async def test_invalid_key_is_a_structured_refusal_before_api(api, churn_csv, key):
    result = await invoke('train_model', data=churn_csv, target='churn', idempotency_key=key)
    assert result.is_error and not api.appels
    assert result.structured_content['data'] is None
    assert result.structured_content['error']['code'] == 'INVALID_INPUT'
    assert result.structured_content['error']['outcome_unknown'] is False


@pytest.mark.parametrize('status,code,retryable,unknown,attempts', [
    (409, 'REQUEST_IN_PROGRESS', True, True, 3),
    (409, 'REQUEST_INTERRUPTED', False, True, 1),
    (503, 'IDEMPOTENCY_RESPONSE_UNAVAILABLE', False, True, 1),
    (422, 'IDEMPOTENCY_KEY_REUSED', False, False, 1),
    (402, 'CREDITS_EXHAUSTED', False, False, 1),
])
async def test_structured_api_errors_preserve_safe_retry_decisions(api, status, code, retryable, unknown, attempts):
    api.repondra('/v1/models/mdl_original/refresh', *[
        httpx.Response(status, json={'message': code},
                       headers={'X-Spavik-Request-Id': 'req_current', 'Retry-After': '2'})
        for _ in range(attempts)
    ])
    result = await invoke('refresh_model', model_id='mdl_original', idempotency_key='original-key')
    payload = result.structured_content
    assert result.is_error and payload['data'] is None
    assert payload['request_id'] == 'req_current' and payload['idempotency_key'] == 'original-key'
    assert payload['error']['code'] == code and payload['error']['http_status'] == status
    assert payload['error']['retryable'] is retryable
    assert payload['error']['outcome_unknown'] is unknown
    assert payload['error']['retry_after_seconds'] == (2 if retryable else None)
    assert len(api.appels) == attempts
    async with Client(serveur.mcp) as client:
        tool = next(t for t in (await client.list_tools()).tools if t.name == 'refresh_model')
    Draft202012Validator(tool.output_schema).validate(payload)


def test_release_version_matches_package_and_lock():
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / 'pyproject.toml').read_text())
    lock = tomllib.loads((root / 'uv.lock').read_text())
    package = next(p for p in lock['package'] if p['name'] == 'spavik-mcp')
    assert __version__ == project['project']['version'] == package['version']
    assert f'## {__version__}' in (root / 'CHANGELOG.md').read_text()
