"""Schemas des donnees structurees, independants du texte destine au modele."""

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field


class Error(BaseModel):
    code: str
    message: str
    http_status: int | None
    retryable: bool = Field(description="Whether the same request may be retried under the documented retry policy.")
    retry_after_seconds: float | None
    outcome_unknown: bool = Field(description="An operation may have taken effect; do not start it again with a new key.")


T = TypeVar("T")


class Result(BaseModel, Generic[T]):
    data: T | None
    error: Error | None
    request_id: str | None
    idempotency_key: str | None
    idempotent_replay: bool
    predictions_remaining: int | None = Field(
        description="X-Spavik-Predictions-Remaining after the call: monthly allowance left plus "
                    "credit balance. Null when the API did not report it, never unlimited.")
    cost: int | None = Field(description="Known credit cost. Null means not reported by the API, never zero.")


class Report(BaseModel):
    # Les diagnostics API peuvent evoluer : les conserver, sans les recalculer.
    model_config = ConfigDict(extra="allow", strict=True)


class Evaluation(Report):
    task: str | None
    target: str | None
    n_rows: int | None
    columns: list[str] | None
    validation: dict[str, Any] | None
    assessment: Any = Field(description="API assessment (status, metric, message), preserved unchanged. Invalid or missing values are accompanied by contract_anomaly.")
    hint: str | None
    trial: dict[str, Any] | None


class Training(Report):
    model_id: str
    name: str | None
    version: int | None
    task: str | None
    target: str
    features: list[str]
    rows: int
    engine_family: str | None
    engine: str | None
    training: dict[str, Any] | None
    next: str


class Prediction(Report):
    predictions: list[dict[str, Any]]
    version: int | None
    engine: str | None


class Backtest(Report):
    target: str | None
    timestamp: str | None
    item_id: str | None
    n_rows: int | None
    columns: list[str] | None
    validation: dict[str, Any] | None
    assessment: Any = Field(description="API assessment (status, metric, message), preserved unchanged, including anomalies.")
    horizon: int | None
    point_estimate: str | None
    hint: str | None
    backtest: dict[str, Any] | None


class Forecast(Report):
    forecast: list[dict[str, Any]]
    engine: str | None


class Outcomes(Report):
    accepted: int | None
    pending_outcomes: int | None
    unresolved: list[Any] | None
    refresh_suggested: bool | None


class Refresh(Report):
    version: dict[str, Any] | None
    outcomes_applied: int | None
    incomplete_outcomes: int | None
    context_size: int | None
    no_pending_outcomes: bool


class Pagination(Report):
    limit: int
    offset: int
    returned: int
    has_more: bool
    next_offset: int | None


class Models(Report):
    models: list[dict[str, Any]]
    pagination: Pagination


class Performance(Report):
    observed: dict[str, Any] | None = None


class Usage(Report):
    plan: str | None
    unlimited: bool | None
    credit_balance: int | None = Field(description="Credit balance: purchased or granted credits, which do not expire. Used once the included credits of the period are spent.")
    included_units_per_month: int | None = Field(default=None, description="Monthly included credits of the plan (100 on Free). Null when the plan has none configured.")
    credits_low: bool | None
    period: dict[str, Any] | None
    totals: dict[str, Any] | None
    by_kind: list[dict[str, Any]] | None


class ModelState(Report):
    model_id: str
    status: str
    next: str
