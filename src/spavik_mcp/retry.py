"""Retry policy from the public OpenAPI contract; no business decisions."""
import math
import time
from email.utils import parsedate_to_datetime

import re

STOP = {"REQUEST_INTERRUPTED", "IDEMPOTENCY_RESPONSE_UNAVAILABLE", "IDEMPOTENCY_KEY_REUSED", "CREDITS_EXHAUSTED"}
DELAYS = {"REQUEST_IN_PROGRESS": 2, "ENGINE_BUSY": 5, "ENGINE_UNAVAILABLE": 5,
          "USAGE_ACCOUNTING_UNAVAILABLE": 5, "RATE_LIMIT_UNAVAILABLE": 5, "REQUEST_LOG_UNAVAILABLE": 5}


# Sans effet a rejouer : calculs sans ecriture, et changements d'etat qui
# aboutissent au meme etat quel que soit le nombre d'appels.
SANS_EFFET = {"/v1/datasets/evaluate", "/v1/forecast/backtest"}
ETAT_STABLE = re.compile(r"^/v1/models/[^/]+/(archive|restore)$")
# Rejouer la suppression d'un modele deja supprime rend 204 et reprend une
# purge que le moteur n'avait pas confirmee : l'etat final est le meme.
SUPPRESSION = re.compile(r"^/v1/models/[^/]+$")


def replay_safe(method, path, idempotent):
    if method == "DELETE":
        return bool(SUPPRESSION.match(path))
    return method == "GET" or idempotent or path in SANS_EFFET or bool(ETAT_STABLE.match(path))


def retry_allowed(status, code, method, path, idempotent):
    if code in STOP:
        return False
    if not replay_safe(method, path, idempotent):
        return False
    if code == "REQUEST_IN_PROGRESS":
        return bool(idempotent)
    return status is None or status in {429, 500, 502, 503, 504}


def retry_delay(value, code, fallback):
    if value is not None:
        try:
            seconds = float(value)
        except (ValueError, TypeError):
            try:
                seconds = parsedate_to_datetime(value).timestamp() - time.time()
            except (ValueError, TypeError, OverflowError):
                seconds = float("nan")
        if math.isfinite(seconds) and seconds >= 0:
            return seconds
    return DELAYS.get(code, fallback)
