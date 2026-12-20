# spavik-mcp

The Spavik MCP server: thirteen tools, the ones that talk to the engine. It runs
as a remote server at `https://mcp.spavik.co/mcp`, in Streamable HTTP, and every
caller brings their own Spavik API key.

## Connect

Nothing to install. Point your MCP client at the URL and send your API key as
`Authorization: Bearer <key>`. Keep the key in the environment rather than in a file:

```sh
export SPAVIK_API_KEY=sk-spv-api-...
claude mcp add --transport http spavik https://mcp.spavik.co/mcp \
  --header "Authorization: Bearer $SPAVIK_API_KEY"
```

Cursor, VS Code, Codex and any client that can set a header work the same way:
the server URL, plus `Authorization: Bearer <your API key>`. Setup guides per
client live in the [MCP documentation](https://docs.spavik.co/mcp).

The server forwards `Authorization` (Bearer scheme only) and `X-Spavik-Api-Key`,
unchanged; `X-Spavik-Api-Key` still works for existing setups. Two different keys
in the two headers are refused by the API with `API_KEY_CONFLICT`. The Spavik
API alone checks credentials, permissions and quotas; the MCP does not verify
keys or cache authentication results.

## The thirteen tools

| Tool | Cost |
| --- | --- |
| `evaluate_data` | free |
| `train_model` | free |
| `predict` | rows × serving engine tariff |
| `backtest_forecast` | free |
| `forecast` | horizon × serving engine tariff, all series included |
| `submit_outcomes` | free |
| `refresh_model` | free |
| `list_models` | free |
| `model_performance` | free |
| `account_usage` | free |
| `archive_model` | free, reversible |
| `restore_model` | free |
| `delete_model` | free, irreversible |

Prediction history is unavailable on every plan. Keep the results and
input features, version, engine and `request_id` values returned by `predict`
if you need them later. Every outcome requires `features` and `actual`, on
every plan; `request_id` is optional correlation metadata. Supply the original
prediction, version and engine to measure performance without inference archives.
For more than 50 outcomes, pass a JSON array as text in `data` so that nested
features and probabilities remain objects. The API accepts up to 1000 outcomes
per batch.

Every billable tool states the tariff rule in its description. Results report
`predictions_remaining` (monthly allowance left plus credit balance), but do not
invent an exact debit: the API does not return that amount. `account_usage` reads the balance at any time, for free.
Cost estimation is unavailable. Legacy `dry_run: true` calls are rejected
without sending a prediction or forecast.

An explicit `predictions_remaining: null` from the API means unlimited:
`account_usage` reports `unlimited: true`, even with a zero credit balance.
Missing availability remains unknown.

Evaluation and backtest results preserve `assessment.status`, `assessment.metric` and `assessment.message`
separately from structural validation. Forecasts accept `point_estimate: "mean"`
(the API default) or `"median"`. `backtest_forecast` accepts the same
`point_estimate` and `quantiles` parameters and returns the API's `point_estimate`.
Use the same horizon, point estimate, quantiles and prepared history for the
backtest and forecast; the comparison applies to the evaluated horizon and
point estimate only.

`model_performance` preserves the full API report and presents
`observed.assessment`, including for regression, alongside the observed scores,
references, per-version results and evaluation counts. No observed outcomes means
no comparison; a missing assessment on an observed report is a contract anomaly.
Complementary metrics, per-class reports, undefined reasons and training context
are forwarded unchanged. Relative error reductions come from the API; the MCP
does not calculate metrics or replace the API conclusion with a legacy verdict.

For forecast evaluation protocol v2, MASE weights eligible series equally and
evaluated points equally within each series. Its observation count is
`evaluation.mase_n_eval`, not `backtest.n_eval`. The MCP preserves API aggregates
and metadata; its preparation guide and tool descriptions require reporting exclusions for zero or
unavailable scales without inferring v2 behavior when metadata is absent.

Outcome reports include `refresh_suggested`; nothing is folded in
automatically, only `refresh_model` integrates outcomes. Refresh results
include `incomplete_outcomes`, so the agent can explain an incomplete batch.

Five resources complete the picture without using up the tool budget:
`spavik://operations` describes what is available, `spavik://models` lists the
first page of active models, `spavik://engine-families` the families and API-configured
default, and `spavik://engines` the available versions and tariffs. Public resource
`spavik://preparation` guides source exploration, data preparation, feature
engineering, leakage prevention and evaluation planning.

`list_models` returns one page per call: `limit` is 1 to 50 (default 50), and
`offset` starts at 0. Its JSON body contains `models` and `pagination`, including
`returned`, `has_more` and `next_offset`. Continue with that offset and the same
`archived` filter when more models are needed; `next_offset: null` ends the list.
Without upstream pagination metadata, a full page may require one final empty
page to establish the end. An empty page at a nonzero offset does not mean the
workspace has no models.
The `spavik://models` resource uses the same envelope, including when empty;
it previously returned an unbounded JSON array. Continue its first page with
`list_models`. Each page makes one API request, apart from retries.

Models have an immutable `engine_family`, optional at creation. Prediction accepts
`engine_version` (such as `presage-2` or `presage-latest`) within that family.
Forecast and backtest accept both. Omitted choices are resolved by the API;
the MCP never chooses a default or pins the training engine for later predictions.
Results distinguish model data version, exact serving engine, HTTP request ID,
and each prediction's identifier used for outcomes.

`include_backtest_predictions: true` returns the historical observations already
evaluated, without extra inference or credits. For forecasting, also set
`backtest: true`. Calibration in evaluation, training and performance responses
is a descriptive diagnostic on the initial test set, not automatic recalibration.
These diagnostics are preserved unchanged.

Retries respect `Retry-After` and keep the original idempotency key and payload.
`REQUEST_INTERRUPTED` and `IDEMPOTENCY_RESPONSE_UNAVAILABLE` stop retries and are
reported as errors requiring inspection, never as a successful refresh.

Data preparation makes data valid; feature engineering makes the signal easier
to learn. The guide can help an agent propose recency, calendar, lag and trailing
aggregate features, and generate reproducible Python or TypeScript code using
its available execution tools. Transformations must use information available
at each prediction cutoff and be identical at training and inference. The MCP
itself does not execute preparation pipelines or provide a feature store.

## What is not exposed, and why

No account deletion, no key management, no billing, no administration.
Plans cap the number of active models, so an agent can archive one
to free a slot: the model stops serving but keeps everything, and
`restore_model` brings it back.

`delete_model` is the one irreversible tool: it deletes a model, active or
archived, for good, with its versions and pending outcomes, through
`DELETE /v1/models/{id}`. Its description tells the agent to use it only when
the user asks for a deletion and to confirm which model first; its
`destructiveHint` lets the client ask for approval. Freeing a slot never
requires it.

## Data travels inside the call

The server runs remotely: it cannot read a file on the user's machine, and a
path is refused with that explanation. `train_model` and `forecast` take the
content of the file in `data`, CSV text with a header row or a JSON array of
objects; the agent reads the file and passes the text. `predict` and
`submit_outcomes` accept up to fifty rows inline, because scoring a single row
is the most common gesture, and take the same `data` content beyond that.

## What the agent is told

The server sends `instructions` at initialisation: what Spavik does, the
journey (train, predict, report outcomes, refresh, measure), and where the
money goes. This overview stays below 4,096 characters, with the workflow,
billing rules and feature engineering in the first 2,048. Detailed preparation
guidance lives in `spavik://preparation`; workflow, billing and account details
live in `spavik://operations`. Essential constraints also remain in the tool
descriptions for clients that cannot read resources.
`serverInfo.version` reports the package version, as does `/health`;
`protocolVersion` is the separately negotiated MCP protocol revision.

Tool input schemas expose positive integer forecast/backtest horizons, the
model pagination bounds, with
examples. Invalid values are rejected before an API request.

Four prompts offer the journey as user-chosen entries:
`prepare_data`, `build_model`, `score_rows`, `close_the_loop`.

Start with `prepare_data` for a business objective and sources such as APIs,
files or databases. The agent uses its own authorized connectors; this MCP
does not access those sources. The public preparation guide requests a report
covering field availability, joins, transformations, unresolved assumptions
and a reusable recipe. Recipes remain in the user's workspace.

Dates do not automatically imply forecasting: future electricity consumption,
for example, may also use regression with explanatory variables available at
prediction time. The guide requires comparable evaluation periods and horizons.
The current `evaluate_data` random split does not validate temporal regression
or unseen-entity generalization where time/group splits are required; the MCP
states that limit and does not add unsupported API parameters.

Instructions and the relevant tool descriptions also explain how to prepare
inputs: observed targets and features available at prediction time, consistent
types and units, missing values, matching identifiers, and the same feature
schema for training and prediction. For time series, they explain regular
intervals, chronological order, gaps, duplicate timestamps, long-format
multiple series and horizons expressed in steps. They also cover the monthly
calendar constraints: month-start or month-end timestamps only,
with a common frequency and calendar anchor across series, evaluated in UTC.
Dates must not be silently shifted to satisfy these constraints. Cleaning must preserve
the meaning of the data; unknown labels or observations must not be invented.

## How a request is handled

The MCP is an independent API integration. Each outgoing request includes
`X-Spavik-Client-Name: spavik-mcp` and `X-Spavik-Client-Version` set to the
server's version. The incoming `User-Agent` is forwarded, with
`spavik-mcp/<version>` as a fallback when absent. Incoming `X-Spavik-Client-*`
headers cannot override the server's identity. The API resolves the connection
IP and authenticated account; the MCP does not forward IP headers.

## Structured results

Each tool publishes an `outputSchema`. Read business data directly from
`structuredContent.data`; `content` keeps the human-readable summary and JSON
for existing clients. Successful results have `error: null`:

```json
{
  "data": {
    "predictions": [{"prediction": 1, "request_id": "req_prediction"}],
    "version": 2,
    "engine": "presage-2"
  },
  "error": null,
  "request_id": "req_http",
  "idempotency_key": "019a00b7-28f6-7000-8000-000000000001",
  "idempotent_replay": false,
  "predictions_remaining": 99,
  "cost": null
}
```

Tool errors set MCP `isError: true`, `data: null`, and an `error` object with
`code`, `message`, `http_status`, `retryable`, `retry_after_seconds` and
`outcome_unknown`. Protocol errors, such as an invalid JSON-RPC message, remain
protocol errors. Never interpret an unknown cost or balance as zero.

## Safe retries across MCP calls

`train_model`, `predict`, `forecast`, `submit_outcomes` and `refresh_model`
accept an optional `idempotency_key`. `archive_model`, `restore_model` and
`delete_model` do not need one: they reach the same state however often they
run, so simply repeat them. A deletion interrupted by `ENGINE_UNAVAILABLE`
leaves the model out of service; calling `delete_model` again finishes the
purge.
Generate a unique key (for example, a UUID) and durably save it with the tool
arguments **before the first call**. Keys contain 1 to 255 printable ASCII
characters without spaces. The MCP forwards the key in the API's
`Idempotency-Key` header and preserves it through internal retries.

If the connection fails or `error.retryable` is true, repeat the same tool
with the same key, arguments and workspace credentials. Respect
`retry_after_seconds` when present. Recovery is valid only within the API
retention window: completed responses expire after 24 hours by default,
measured from operation creation. Expired completed keys can execute and
charge again. Unresolved keys remain protected. Do not automatically replay
an operation after the retention window.

The response exposes the key on success and failure. An API replay is marked
`idempotent_replay: true`. Reusing a key with different input is refused.
Stop when `error.retryable` is false. `REQUEST_INTERRUPTED` and
`IDEMPOTENCY_RESPONSE_UNAVAILABLE` require investigation; never bypass them
by generating a new key. Keep the HTTP `request_id` for support. The MCP
does not expose an operation-status lookup; it uses the API's existing
response-replay mechanism.

Omitting the key remains supported: the MCP generates one for that invocation.
Internal HTTP retries stay protected, but if the entire MCP response is lost,
the client cannot recover that generated key. Supplying it beforehand closes
that gap.

## Release versions

`serverInfo.version`, `/health` and outgoing `X-Spavik-Client-Version` identify
the package release. They are distinct from the negotiated MCP protocol
revision. See [CHANGELOG.md](CHANGELOG.md) for changes and migration notes.
Version 0.2.0 replaces the old structured `result` string with the `data`
object and result envelope; the readable `content` remains available.

## Request authentication

1. Discovery (`initialize`, `tools/list`, prompts) is public and needs no API call.
2. When a tool or resource calls the API, the MCP forwards `Authorization`
   (Bearer scheme) and `X-Spavik-Api-Key` from that HTTP request, unchanged. It makes no preliminary key-verification call.
3. A client is created only when needed, reused within that request, then closed
   and released when it ends. Credentials and clients are never cached across requests.
4. API refusals become MCP tool errors (`isError: true`), or resource errors.
   A tool error is carried in the MCP response, not an HTTP authentication challenge.

There is no database, OAuth flow, protected-resource metadata or server API key.
A missing header stays missing, even if `SPAVIK_API_KEY` is set in the server's
process. See [ACCESS.md](ACCESS.md) for the access specification.

## Running the server

```sh
SPAVIK_MCP_ALLOWED_HOSTS=mcp.spavik.co spavik-mcp-http
```

| Variable | Role | Default |
| --- | --- | --- |
| `SPAVIK_BASE_URL` | the Spavik API the tools call | `https://api.spavik.co` |
| `SPAVIK_MCP_ALLOWED_HOSTS` | hosts accepted in `Host`, anything else gets `421` | local machine only |
| `SPAVIK_MCP_ALLOWED_ORIGINS` | browser origins accepted | none |
| `SPAVIK_MCP_PATH` | path of the MCP endpoint; any other path than `/` also answers at `/`, where the endpoint lived until 0.5.1 | `/mcp` |
| `SPAVIK_MCP_BIND` | listening interface | `127.0.0.1` |
| `PORT` | listening port | `8765` |
| `SPAVIK_MCP_TRUSTED_PROXIES` | proxies whose `X-Forwarded-*` headers are trusted | `127.0.0.1` |

`GET /health` answers load balancers and browser checks. `/` is the MCP endpoint,
not a web page; a GET can open a stream that stays connected.
The API decides whether a forwarded call
is authorized; discovery remains public.

## Running with Docker

```sh
docker build -t spavik-mcp .
docker run --rm -p 8080:8080 spavik-mcp
```

The image listens on `0.0.0.0:8080` and trusts `X-Forwarded-*` headers from any
proxy, as expected behind a platform that terminates TLS; set
`SPAVIK_MCP_TRUSTED_PROXIES` otherwise. The image is built from this repository
alone. The MCP calls the REST API directly through `httpx`; no Spavik SDK is
required.

## What the server honours from the specification

- a tool refusal leaves with `isError: true`, so the model corrects and
  retries, instead of a text that would pass for a success;
- every tool is annotated: `delete_model` alone is destructive, none is
  open-world, five are read-only;
- the tool list comes out in a stable order, for client caches;
- nothing essential depends on a resource, since some clients ignore them;
- `Origin` and `Host` are validated; requests are stateless, one POST endpoint.

## Development

```sh
uv sync --locked --all-extras
.venv/bin/python -m pytest -q
```

To try it with the MCP Inspector, local instance or deployed server, the
key goes in the request headers. In the web UI: Transport Type "Streamable
HTTP", the server URL, add a custom request header named `Authorization` with
`Bearer <your key>` as its value. Discovery works without a key;
tools that require access return the API's
refusal when called without the required credential. No OAuth setup is needed.

```sh
.venv/bin/spavik-mcp-http
npx @modelcontextprotocol/inspector --cli http://127.0.0.1:8765/mcp --transport http \
  --header "Authorization: Bearer sk-spv-..." --method tools/list
```


## Dependency maintenance

Development requires Python 3.11 or later and uv 0.13.6. Install uv using
the [official instructions](https://docs.astral.sh/uv/getting-started/installation/).
`uv sync --locked --all-extras` creates the development environment from
`uv.lock`; run `uv pip check` and `uv run --locked --all-extras pip-audit --skip-editable`
to verify it. To update dependencies, run `uv lock --upgrade`, review
the diff, synchronize, and run all tests and the audit before merging.
Build-backend constraints in `pyproject.toml` must be updated together with
their matching lock entries. CI audits the installed dependencies without
ignoring advisories. No automatic deployment or publication is configured.

GitHub Actions runs the tests, the audit and the image build on every push to
`main` and every Monday. The maintainers update dependencies and Docker digests
together, and review major upgrades separately.

## Contributing and security

This repository shows the source of the hosted server. Issues are welcome;
pull requests are not accepted, see [CONTRIBUTING.md](CONTRIBUTING.md). Report
vulnerabilities privately as described in [SECURITY.md](SECURITY.md).

## License

Apache License 2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE). The hosted
service at `mcp.spavik.co` and the Spavik API are separate products.
