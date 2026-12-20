"""MCP wire contract against controlled REST responses, independent of SDKs."""
import json
import httpx
import pytest
from mcp.server.mcpserver.exceptions import ResourceError
from spavik_mcp import serveur
from spavik_mcp.api import ApiSpavik

ROWS = [{'x': i, 'y': i % 2} for i in range(120)]
POINTS = [{'series': 'a', 'window': 0, 'timestamp': '2026-10-01', 'actual': 3,
           'prediction': 2, 'naive_prediction': 1, 'constant_prediction': 1, 'quantiles': {}}]
CALIBRATION = {'available': False, 'unavailable_reason': 'missing_probabilities', 'per_class': []}

def body(result):
    return result.structured_content['data']


def test_tools_forward_family_version_and_diagnostics(monkeypatch):
    calls = []
    def handle(request):
        calls.append(request)
        path = request.url.path
        sent = json.loads(request.content) if request.content else {}
        assert 'engine' not in sent
        if path == '/v1/models':
            result = {'model': {'id': 'mdl_test', 'engine_family': 'presage', 'latest_version': 7},
                      'version': {'version': 7, 'calibration': CALIBRATION}}
        elif path == '/v1/models/mdl_test':
            result = {'id': 'mdl_test', 'engine_family': 'presage', 'latest_version': 7}
        elif path.endswith('/predict'):
            result = {'version': 7, 'predictions': [{'request_id': 'req_prediction', 'prediction': 1}]}
        elif path.endswith('/evaluate'):
            result = {'assessment': {'status': 'inconclusive', 'metric': 'AUC', 'message': 'Missing evidence'}, 'trial': {'calibration': CALIBRATION}}
        elif path.endswith('/performance'):
            result = {'observed': None, 'training_calibration': CALIBRATION}
        else:
            result = {'assessment': {'status': 'inconclusive', 'metric': 'MASE', 'message': 'Missing evidence'}, 'backtest': {'predictions': POINTS}, 'forecast_csv': 'y_prediction\n2'}
        return httpx.Response(200, json=result, headers={'X-Spavik-Request-Id': 'req_http', 'X-Spavik-Model-Version': 'presage-2'})
    with httpx.Client(transport=httpx.MockTransport(handle)) as transport:
        monkeypatch.setattr(serveur.boite, '_client', ApiSpavik(transport))
        trained = body(serveur.train_model(json.dumps(ROWS), 'y'))
        assert len(calls) == 1 and json.loads(calls[-1].content) == {'data': ROWS, 'target': 'y'}
        assert trained['engine_family'] == 'presage' and trained['version'] == 7
        assert trained['training']['calibration'] == CALIBRATION
        result = serveur.predict('mdl_test', rows=[{'x': 1}], engine_version='presage-latest')
        assert json.loads(calls[-1].content) == {'rows': [{'x': 1}], 'engine_version': 'presage-latest'}
        assert body(result)['engine'] == 'presage-2' and body(result)['version'] == 7
        assert body(result)['predictions'][0]['request_id'] == 'req_prediction'
        assert 'cost: not reported by the API' in result.content[0].text
        for fn in (serveur.forecast, serveur.backtest_forecast):
            options = {'target': 'y', 'horizon': 2, 'engine_family': 'presage', 'engine_version': 'presage-2', 'include_backtest_predictions': True}
            if fn is serveur.forecast: options['backtest'] = True
            result = body(fn(data=json.dumps(ROWS), **options))
            assert json.loads(calls[-1].content) == {'data': ROWS, **options}
            assert result['backtest']['predictions'] == POINTS
        assert body(serveur.evaluate_data(json.dumps(ROWS), 'y'))['trial']['calibration'] == CALIBRATION
        report = body(serveur.model_performance('mdl_test'))
        assert report['training_calibration'] == CALIBRATION


def test_catalogue_failure_is_not_an_empty_catalogue(monkeypatch):
    def handle(request):
        return httpx.Response(503, json={'message': 'ENGINE_UNAVAILABLE'}, headers={'X-Spavik-Request-Id': 'req_engine'})
    with httpx.Client(transport=httpx.MockTransport(handle)) as transport:
        monkeypatch.setattr(serveur.boite, '_client', ApiSpavik(transport, sleep=lambda _: None))
        with pytest.raises(ResourceError, match='ENGINE_UNAVAILABLE'):
            serveur.moteurs()


@pytest.mark.parametrize('code', ['REQUEST_INTERRUPTED', 'IDEMPOTENCY_RESPONSE_UNAVAILABLE'])
def test_refresh_uncertainty_is_a_tool_error(monkeypatch, code):
    calls = []
    def handle(request):
        calls.append(request)
        return httpx.Response(503, json={'message': code}, headers={'X-Spavik-Request-Id': 'req_uncertain'})
    with httpx.Client(transport=httpx.MockTransport(handle)) as transport:
        monkeypatch.setattr(serveur.boite, '_client', ApiSpavik(transport, sleep=lambda _: None))
        result = serveur.refresh_model('mdl_test', idempotency_key='refresh-original')
        assert result.is_error
        assert result.structured_content['error']['code'] == code
        assert result.structured_content['error']['retryable'] is False
        assert result.structured_content['idempotency_key'] == 'refresh-original'
        assert 'Do not retry with a new key' in result.content[0].text
    assert len(calls) == 1
