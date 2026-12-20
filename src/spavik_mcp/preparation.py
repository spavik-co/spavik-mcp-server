"""Guide statique de preparation, accessible sans cle ni appel a l'API."""

GUIDE = """\
Spavik preparation guide: from business sources to a prediction-ready dataset

1. Define the decision before choosing a tool
Ask in plain language what to predict, for whom or what, when the prediction
will be requested, how far ahead, and what business result would make it useful.
Define one observation, the target, prediction cutoff and outcome window.
Ask only for missing information; distinguish confirmed facts from assumptions.

2. Explore the accessible sources
Sources may be APIs, flat files, spreadsheets, databases or several of these.
Use your available connectors and execution tools, within the user's authorized
scope. This MCP does not fetch source URLs, query databases or read local files.
If access is missing, explain what connection or extract is needed.
Inspect schema, meaning, units, missingness, duplicates, coverage, update
frequency, event timestamps and actual availability timestamps. Small samples
help understand structure but cannot establish full-data quality or signal.
Check API pagination and extraction completeness. Preserve the original sources.

3. Choose a formulation
A category suggests classification; a quantity explained by features suggests
regression. Future values of a regularly sampled series suggest forecasting.
A date column alone does not decide the method. For a future quantity, consider
regression too when explanatory variables will be available for the requested
horizon. Forecasting and regression can be alternative formulations of the same
business question. Do not promise that either always wins.
Electricity example: compare consumption-history forecasting with regression
using calendar, building characteristics, past consumption, weather forecasts
and planned occupancy when available at the cutoff. Tomorrow's observed weather
is not a valid substitute for the forecast issued today. Historical evaluation
ideally needs archived forecasts with issue times, not hindsight weather.
Do not assume the forecasting tools use arbitrary extra columns as covariates.
Follow their exposed arguments and documented input roles. Do not promise
regression extrapolation beyond observed target values or use a time index alone
as a substitute for forecasting a trend.

4. Reconstruct what was known at each prediction cutoff
Construct historical examples with observed outcomes. An unknown or not-yet-
mature outcome is not a negative label; set it aside or explain why it cannot
be evaluated yet. Never fabricate labels or historical snapshots.
For each candidate field record its source, meaning, availability time, proposed
role (target, feature, timestamp, entity/matching ID), decision (keep, exclude,
clarify) and reason. A strong association is not proof of usefulness or leakage.
Unique numeric values do not automatically make a field an identifier.
Keep matching-only IDs outside the feature matrix, retaining a local row mapping.
Ask the user when availability or business meaning is ambiguous. Mark unresolved
fields explicitly; do not silently certify them as leakage-free.
A current customer snapshot may contain updates made after the historical
outcome. Event time alone does not prove the value was available at that time.
Build as-of joins and trailing aggregates using only information available by
the cutoff; exclude the outcome window. Check join cardinality and row counts:
one-to-many joins can duplicate targets and distort evaluation.
Lagged consumption must precede the cutoff. At a multi-step horizon, actual
intermediate future consumption is unavailable; do not use it as a lag.
Exclude direct target copies, outcome-derived fields and post-event status.
State when the source lacks the history required to reconstruct valid examples.

5. Prepare valid data, then engineer useful features
Keep one row per defined observation, consistent units and category labels.
Inspect empty, constant or duplicate columns and distinguish accidental duplicate
records from legitimate repeated observations of an entity.
Public plans accept at most 30 feature columns, target excluded; wider tables
are refused with TOO_MANY_COLUMNS. Choose columns from their business meaning
first, then use evaluate_data with explain=true to see which ones the trial
relies on. Rows beyond the plan context are sampled, not refused.
Represent missing features as null in JSON or empty CSV cells, not invented zeros.
Do not invent category codes, interpolate gaps or aggregate without explaining
the business meaning. For forecasting, sort each series, normalize time zones,
choose the interval, resolve duplicate timestamps and investigate missing periods.
Use long format for multiple series and assess history separately for each one.
Monthly series must use month-start or month-end timestamps. Other fixed monthly
days, including days clamped to the end of a short month, are unsupported.
All series must share the same frequency and calendar anchor, evaluated in UTC.
Do not silently shift observations to satisfy these constraints; justify any
change using the business meaning and record it in the preparation recipe.
Learn imputation, scaling, target encoding or statistical feature selection only
on training partitions, then apply to held-out data. Do not fit them on the whole
dataset before an evaluator splits it. If the workflow cannot enforce that
boundary, avoid those learned transformations or report the limitation.
Data preparation makes data valid; feature engineering makes the signal easier
to learn. Cleaning types, missingness, duplicates and leakage does not replace
creating useful variables. Propose features with a business reason and available
history: days_since_signup, days_since_last_login, sales_7d, sales_30d,
day_of_week, is_weekend, demand_yesterday or demand_same_day_last_week.
Compute elapsed days relative to each prediction cutoff, never extraction time
or today's date for historical rows. Trailing windows and lags must exclude the
outcome window and any information not yet available at that cutoff. Explain
timezone, entity grouping, window boundaries and treatment of sparse history.
Use identical feature definitions at training and inference; preserve required
raw history or state. A lag of tomorrow's observed demand is not available for
a multi-step prediction issued today. Feature engineering does not guarantee
improved scores: evaluate proposed features with an appropriate held-out protocol.
When authorized execution tools are available, generate reproducible Python or
TypeScript preparation code in the user's workspace, with inputs, output schema
and checks. The Spavik SDK sends prepared rows; it does not automatically create
these features. This MCP advises and calls the API; it has no source connector,
feature store or autonomous preparation execution service.

Keep a reproducible recipe: extraction/query, source version or cutoff, joins,
filters, target definition, transformations, exclusions and final schema.
Use the same recipe and feature availability rules for future predictions.

6. Select an honest evaluation protocol
Read the current tool descriptions. evaluate_data currently uses a random row
split and exposes no temporal or group split controls. This does not validate
future performance of temporal regression or generalization to unseen entities.
Repeated customer observations may require entity separation, time separation,
or both, depending on the intended use. Do not replace needed temporal regression
validation with backtest_forecast: that tool evaluates the forecasting approach.
backtest_forecast replays earlier history against later observations at the
specified horizon. It does not evaluate an arbitrary regression model.
Use the same horizon, point_estimate (mean by default, or median), quantiles,
prepared history and column roles for backtest_forecast and forecast. The
comparison applies only to the evaluated horizon and point_estimate.
When the required protocol is unavailable, state that limitation and what remains
unverified. An exploratory random-split score must be labelled as such; do not
invent API parameters or claim that this MCP ran an unsupported evaluation.
To compare approaches, use the same held-out periods, entities, horizon, target
units, metrics and information available at each cutoff. A random-split regression
score and a temporal forecast backtest are not a fair ranking.
Avoid repeatedly selecting fields against the same test score; reserve an
untouched final test where a suitable evaluation workflow is available.
Explain the API's assessment.status, assessment.metric and assessment.message
unchanged, alongside references, uncertainty and coverage. A good
score neither proves absence of leakage nor guarantees future performance.
The four statuses are better_than_baseline (strictly better than every required
reference), not_better_than_baseline (not better than all required references),
inconclusive (missing or invalid comparison evidence), and not_evaluated
(validation prevented the trial). These describe this trial, not future reliability.
Missing assessment is a contract anomaly, never an inferred inconclusive result.
Do not substitute legacy signal or verdict fields or recompute the assessment.
For model_performance, read observed.assessment and the per-version reports.
Preserve primary and complementary scores, matching baselines, class reports,
positive class, aggregation, decision rules and evaluated observation counts.
Explain null metrics using metric_context.undefined_reasons; never treat them as
zero or reconstruct missing probabilities from hard labels. Report relative error
reductions only when returned by the API. Coverage is compared with its nominal
target alongside interval width in target units; more coverage alone is not better.
For forecast evaluation.protocol_version=2, MASE weights eligible series equally
and evaluated points equally within each series. Its observation count is
evaluation.mase_n_eval, not backtest.n_eval. Report excluded series and returned
reasons: zero or unavailable scales exclude a series from every MASE comparison.
Preserve returned aggregates rather than averaging window scores. Without the
protocol metadata, do not infer v2 weighting or exclusions.

7. Execute and hand over
Before evaluation, present a compact preparation report:
- Objective, observation unit, target, prediction cutoff, horizon, success metric.
- Sources accessed, historical coverage, missing access or unavailable history.
- Candidate approaches and the reason for the chosen formulation.
- Field decisions with availability evidence, exclusions and open questions.
- Data preparation decisions, schema, row counts and data-quality issues.
- Proposed engineered features, availability evidence and reproducible code.
- Evaluation protocol, supported capabilities and remaining limitations.
After evaluation add the returned results, uncertainty and recommended next step.
Tabular path: evaluate_data -> train_model -> predict, when evidence supports it.
Time-series path: backtest_forecast -> forecast. No train_model for forecasting.
Send prepared CSV text or a serialized JSON array of flat objects, never a path,
URL or database credential. Supply only fields required for the chosen task.
Keep identifiers locally to associate predictions and request_ids with outcomes.
Retain the recipe in the user's workspace; this MCP does not persist preparation
recipes. Do not claim an in-training prediction is independent validation.
Read the billing rules and account_usage before paid calls; evaluation is free.
"""
