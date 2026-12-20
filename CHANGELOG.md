# Changelog

## 0.6.0

- First public release of the source, under the Apache License 2.0.
- The MCP endpoint moves to `https://mcp.spavik.co/mcp`, the usual path for a
  Streamable HTTP server. The root keeps answering as an alias of the same
  endpoint, so configurations that point at `https://mcp.spavik.co` keep
  working. `SPAVIK_MCP_PATH` now defaults to `/mcp`; set it to `/` to serve
  the root only, as before.
- New `delete_model` tool: deletes a model for good through
  `DELETE /v1/models/{id}`, active or archived, with its versions and pending
  outcomes. It is the only tool annotated `destructiveHint: true`; its
  description restricts it to an explicit request from the user, and
  `archive_model` stays the way to free a slot. Repeating it is harmless and
  finishes a purge the engine had not confirmed. The server instructions and
  `spavik://operations` no longer say that nothing deletes models.
- Automatic model updates are gone, as on the API: `train_model` no longer
  takes `auto_update`, and `submit_outcomes` no longer returns
  `refresh_triggered`. Outcomes are folded in only by `refresh_model`, which
  `refresh_suggested` recommends. Requires the API release of 2026-12-19.
- Webhooks are no longer listed among the features left out: the API has none.

## 0.5.1

- The API key can be sent as `Authorization: Bearer <key>`, now the
  recommended form, as on the Spavik API. The server forwards a Bearer
  `Authorization` unchanged, next to `X-Spavik-Api-Key`, which keeps working;
  other `Authorization` schemes are not forwarded. Two different keys in the
  two headers come back as `API_KEY_CONFLICT`, refused by the API, with a
  message asking the user to keep only one. Authentication messages name both
  headers. Requires the API version that accepts Bearer keys.

Security fixes from the November 2026 audit.

- Data tools refuse a request without `X-Spavik-Api-Key` before reading the
  data (AUTH_REQUIRED, nothing sent). The API refused it anyway, after the
  server had converted up to 4 MiB of CSV into 400 MiB of memory.
- CSV and JSON data are bounded while being read: 50,000 rows (the API limit
  per request), 1,000 columns, 2,000,000 cells. Larger data is refused with
  INVALID_INPUT and a request to split it.
- A `Retry-After` above 10 seconds is not waited for: the error returns at
  once with `retry_after_seconds`. Retries stop before 285 seconds per tool
  call, under the Cloud Run timeout.
- API messages and error codes reach the model on one line, without control
  characters, at most 500 characters. The instructions say that model names,
  column names and API messages are data, not instructions.
- An API key with characters an HTTP header cannot carry is refused locally
  (API_KEY_INVALID, nothing sent) instead of an uncertain transport error.
  The relayed User-Agent is limited to 256 printable characters.
- Responses carry `X-Content-Type-Options: nosniff` and
  `Cache-Control: no-store`. Uvicorn no longer writes access logs: the client
  address it saw came from a forwarded header; Cloud Run logs the real one.
- Deployment: Cloud Run runs as a dedicated service account without any role
  (`RUN_SERVICE_ACCOUNT`), deploys the image of the current commit instead of
  `:latest`, and CI and Cloud Build install uv checked by hash. The smoke
  test refuses a non-https URL.

## 0.5.0

- Breaking: evaluate_data no longer takes `engine_family`. The API ignores it
  on `POST /v1/datasets/evaluate`, which always runs the trial on the default
  engine; the family is chosen when the model is created, with train_model.
- train_model refuses locally a table under 100 rows, or under 100 rows with
  an observed target, as the API now does (it accepted 10). The evaluate_data
  and train_model descriptions state the new minimum and the warning under
  200 rows.
- The instructions tell the agent to omit `engine_family` and
  `engine_version`, and to offer no engine choice, while spavik://engines
  lists a single engine. predict states which version an omitted
  `engine_version` selects: the highest version with status `default`.
- A 401 `TOKEN_INVALID`, what the API answers today when no key reaches it,
  is reported as an authentication refusal like `AUTH_REQUIRED`.
- Security: opentelemetry-api moves to 1.45.2 (CVE-2026-126360), a
  dependency of the MCP SDK.

## 0.4.1

- The instructions and tool descriptions state the new Free plan: 100
  credits a month, reset on the first of each calendar month (UTC), instead
  of one-time signup credits. `credit_balance` is described as purchased or
  granted credits.

## 0.4.0

- evaluate_data accepts `explain`: the API then ranks every feature column in
  `trial.feature_importance`, so the agent can choose which columns to keep
  before training. Its timeout rises to 280 s when explain is requested.
- The tools and the preparation guide state the column limit of public plans
  (30 feature columns, target excluded). A `TOO_MANY_COLUMNS` refusal tells
  the agent that nothing was created and how to reduce the table.
- account_usage returns `included_units_per_month`, and its summary line gives
  the consumption of the period against the included credits, the reset date
  and the credit balance, for example "2984 of 30000 included credits used
  this period, resets at 2026-12-01T00:00:00.000Z, 500 credit(s) in balance".

## 0.3.1

- Security: stop trusting the eMudhra emSign certificates, whose private keys
  were found to be weak. certifi moves to 2026.10.23 (fixed in 2026.10.19,
  GHSA-6q48-6c7w-9gw2), so the server no longer accepts them on its HTTPS calls
  to the API. The image is built on Python 3.13.18, which also rejects the
  compromised intermediates, and uses uv 0.13.6 (fixed in 0.13.4,
  GHSA-hq85-5cpj-mr62). CI and Cloud Build use the same versions.

## 0.3.0

- Breaking: the result envelope field `credits_remaining` is now
  `predictions_remaining`, the name of the `X-Spavik-Predictions-Remaining`
  header it copies (monthly allowance left plus credit balance). The readable
  text says `predictions remaining`. The value comes only from that header;
  response bodies were searched for `credits_remaining` and `balance`, which
  the API never sends.
- `account_usage` reads `unlimited_usage` first: only an explicit `true`, or an
  explicit null `predictions_remaining`, reports unlimited usage.
- A `CREDITS_EXHAUSTED` refusal no longer prints `Balance: None. Required:
  None`: API errors carry no amounts. It points to `account_usage` instead.
- CSV values with a leading zero, such as `007` or a postal code, stay text.
  Only plain decimal notation becomes a number; `1_000`, `nan` and `inf` stay
  text.

## 0.2.1

- `archive_model` and `restore_model` no longer accept `idempotency_key` and no
  longer send `Idempotency-Key`: the API does not declare it on these routes.
  Both calls reach the same state however often they run, so the server still
  retries them after a network failure or a 429/5xx, and an agent can simply
  repeat them. The five billable or creating mutations keep `idempotency_key`.

## 0.2.0

### Structured tool results

- Every tool publishes an `outputSchema` and returns business fields as an
  object in `structuredContent.data`. Clients no longer need to parse JSON
  out of a text string. Existing readable text remains in `content`.
- The result envelope includes `error`, `request_id`, `idempotency_key`,
  `idempotent_replay`, `credits_remaining` and `cost`. Unknown values remain
  null. API reports, assessments and extra diagnostics are preserved.
- Tool execution and argument-validation errors carry `isError: true` and a
  structured error with code, HTTP status and retry guidance. Protocol errors
  such as malformed JSON remain MCP protocol errors.

### Recovering an interrupted call

- All seven mutation tools accept an optional `idempotency_key`. Save a key
  and the arguments before the first call, then reuse both for safe recovery
  within the API retention window (24 hours by default).
- The MCP preserves the key across internal retries and exposes it on success
  and failure, including exhausted network failures. Without a supplied key,
  it generates one; that cannot recover a completely lost MCP response.
- Successful API replays set `idempotent_replay: true`. Uncertain API errors
  stop retries as required by the API contract. No operation-status endpoint
  is added: recovery uses the existing API replay contract.

### Compatibility and migration

- `structuredContent.result` (a string) is replaced by `structuredContent.data`
  (an object) and the common result envelope. Update structured consumers.
  Text consumers can continue reading `content`.
- `refresh_model` with no pending outcomes now also has a structured result
  with `no_pending_outcomes: true`; its explanatory text remains.
- This release includes the removal of `prediction_history` for every plan.
  Keep prediction results in the client application.
- Every submitted outcome requires non-empty `features` and `actual`.
  `request_id` is optional correlation metadata. Supply the original
  `prediction`, `version` and exact `engine` for performance measurement.
  Send batches larger than 50 outcomes as serialized JSON in `data`.

`serverInfo.version`, `/health`, the package and outgoing client identification
now report `0.2.0`. The negotiated MCP `protocolVersion` is independent.

## 0.1.0

Initial prerelease. Several development deployments shared this version;
their exact sources are identified by their Git commits and container digests.
