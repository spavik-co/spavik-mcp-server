"""Transport REST interne au MCP, sans dependance a un SDK Spavik."""

from __future__ import annotations

import os
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from . import __version__
from .retry import SANS_EFFET, replay_safe, retry_allowed, retry_delay

# Une attente plus longue n'est pas faite ici : l'erreur part aussitot avec
# retry_after_seconds, et l'agent decide. Un Retry-After d'une heure ne doit
# pas immobiliser un fil de l'instance.
MAX_ATTENTE = 10.0
# Reprises comprises, un appel d'outil s'arrete avant le delai de Cloud Run
# (300 s) : au-dela, le client est deja parti et le fil travaillerait pour rien.
ECHEANCE_APPEL = 285.0

# Les messages de l'API peuvent citer des noms choisis par un utilisateur
# (colonnes, modeles) : une ligne, sans caracteres de controle, bornee.
MAX_MESSAGE = 500


def texte_sur(valeur: Any, limite: int = MAX_MESSAGE) -> str:
    texte = " ".join("".join(c if c.isprintable() else " " for c in str(valeur)).split())
    return texte if len(texte) <= limite else texte[:limite - 3] + "..."


class DataError(ValueError):
    """Entree MCP refusee avant l'appel API."""


class ApiError(Exception):
    def __init__(self, message: str, *, status: int = 0, code: str | None = None,
                 request_id: str | None = None, body: Any = None):
        self.status = status
        self.code = code
        self.request_id = request_id
        self.body = body if isinstance(body, dict) else {}
        self.idempotency_key: str | None = None
        self.retryable = False
        self.retry_after_seconds: float | None = None
        self.outcome_unknown = False
        super().__init__(message + (f" (request_id: {request_id})" if request_id else ""))


@dataclass
class Response:
    data: Any
    request_id: str | None = None
    predictions_remaining: int | None = None
    engine: str | None = None
    idempotency_key: str | None = None
    idempotent_replay: bool = False


def model_path(model_id: str, operation: str = "") -> str:
    if not model_id or model_id in {".", ".."}:
        raise DataError("Provide a valid model identifier.")
    return f"/v1/models/{quote(model_id, safe='')}" + (f"/{operation}" if operation else "")


class ApiSpavik:
    """HTTP JSON, reprises et pagination, limites a une requete MCP."""

    def __init__(self, transport: httpx.Client, *, base_url: str | None = None,
                 user_agent: str | None = None, sleep=time.sleep, clock=time.monotonic):
        self.transport = transport
        self.base_url = (base_url or os.environ.get("SPAVIK_BASE_URL")
                         or "https://api.spavik.co").rstrip("/")
        self.sleep = sleep
        self.clock = clock
        self.user_agent = user_agent or f"spavik-mcp/{__version__}"

    def request(self, method: str, path: str, *, body=None, params=None,
                timeout: float = 30, idempotent: bool = False,
                idempotency_key: str | None = None) -> Response:
        if idempotency_key is not None:
            if not isinstance(idempotency_key, str) or not re.fullmatch(r"[!-~]{1,255}", idempotency_key):
                raise DataError("idempotency_key must contain 1 to 255 printable ASCII characters without spaces.")
            if not idempotent:
                raise DataError("This operation does not support an idempotency key.")
        headers = {
            "Accept": "application/json",
            "User-Agent": self.user_agent,
            "X-Spavik-Client-Name": "spavik-mcp",
            "X-Spavik-Client-Version": __version__,
        }
        if idempotent:
            headers["Idempotency-Key"] = idempotency_key or uuid.uuid4().hex
        key = headers.get("Idempotency-Key")
        retryable = replay_safe(method, path, idempotent)
        mutating = method != "GET" and path not in SANS_EFFET
        echeance = self.clock() + ECHEANCE_APPEL

        def peut_attendre(attente: float) -> bool:
            return attente <= MAX_ATTENTE and self.clock() + attente + 1 < echeance

        for attempt in range(3):
            try:
                response = self.transport.request(
                    method, self.base_url + path, headers=headers, json=body, params=params,
                    timeout=max(1.0, min(timeout, echeance - self.clock())), follow_redirects=False,
                )
            except httpx.TransportError as exc:
                if retryable and attempt < 2 and peut_attendre(0.5 * 2 ** attempt):
                    self.sleep(0.5 * 2 ** attempt)
                    continue
                error = ApiError(f"API transport failed: {type(exc).__name__}.", code="TRANSPORT_ERROR")
                error.idempotency_key = key
                error.retryable = retryable
                error.outcome_unknown = mutating
                raise error from exc
            try:
                result = self._decode(response)
                result.idempotency_key = key
                result.idempotent_replay = response.headers.get("Idempotent-Replay", "").lower() == "true"
                return result
            except ApiError as exc:
                exc.idempotency_key = key
                exc.retryable = retry_allowed(response.status_code, exc.code, method, path, idempotent)
                exc.retry_after_seconds = (retry_delay(response.headers.get("Retry-After"), exc.code,
                                                       0.5 * 2 ** attempt) if exc.retryable else None)
                exc.outcome_unknown = mutating and (
                    response.status_code >= 500 or response.is_success or exc.code in {
                        "REQUEST_IN_PROGRESS", "REQUEST_INTERRUPTED", "IDEMPOTENCY_RESPONSE_UNAVAILABLE",
                    })
                if attempt < 2 and exc.retryable and peut_attendre(exc.retry_after_seconds):
                    self.sleep(exc.retry_after_seconds)
                    continue
                raise
        raise AssertionError("Unreachable retry state")

    @staticmethod
    def _decode(response: httpx.Response) -> Response:
        rid = response.headers.get("x-spavik-request-id") or response.headers.get("x-request-id")
        body = None
        if response.content.strip():
            try:
                body = response.json()
            except ValueError as exc:
                raise ApiError("API returned a non-JSON or invalid JSON response.",
                               status=response.status_code, code="INVALID_API_RESPONSE", request_id=rid) from exc
        if not response.is_success:
            error = body if isinstance(body, dict) else {}
            raise ApiError(texte_sur(error.get("messageDetail") or error.get("message") or
                                     f"API returned HTTP {response.status_code}."),
                           status=response.status_code,
                           code=texte_sur(error["message"], 64) if error.get("message") else None,
                           request_id=rid, body=error)
        # L'API ne rend le disponible qu'en en-tete, jamais dans le corps.
        try:
            reste = int(response.headers["x-spavik-predictions-remaining"])
        except (KeyError, ValueError):
            reste = None
        return Response(body, rid, reste, response.headers.get("x-spavik-model-version")
                        or (body.get("engine") if isinstance(body, dict) else None))

    def get(self, path: str, **kwargs) -> Response:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs) -> Response:
        return self.request("POST", path, **kwargs)

    def delete(self, path: str, **kwargs) -> Response:
        return self.request("DELETE", path, **kwargs)

    def models_page(self, *, limit=50, offset=0, status=None):
        """Une seule page ; le client MCP decide s'il a besoin de la suivante."""
        params = {"limit": limit, "offset": offset}
        if status is not None:
            params["status"] = status
        page = self.get("/v1/models", params=params, timeout=15).data
        if not isinstance(page, dict) or not isinstance(page.get("data"), list):
            raise ApiError("API returned an invalid model list.")
        items = page["data"]
        pagination = page.get("pagination") or {}
        if not isinstance(pagination, dict):
            raise ApiError("API returned invalid model pagination.")
        next_offset = offset + len(items)
        total = pagination.get("total")
        if not items:
            has_more = False
        elif isinstance(pagination.get("has_more"), bool):
            has_more = pagination["has_more"]
        elif type(total) is int and total >= 0:
            has_more = next_offset < total
        else:
            # Sans metadonnees, une page pleine peut avoir une suite.
            has_more = len(items) >= limit
        return {"data": items, "pagination": {
            **pagination, "limit": limit, "offset": offset, "returned": len(items),
            "has_more": has_more, "next_offset": next_offset if has_more else None,
        }}

    def engines(self) -> list:
        body = self.get("/v1/engines", timeout=15).data
        if not isinstance(body, list):
            raise ApiError("API returned an invalid engine catalogue.")
        return body

    def engine_families(self) -> list:
        body = self.get("/v1/engine-families", timeout=15).data
        if not isinstance(body, list):
            raise ApiError("API returned an invalid family catalogue.")
        return body

    def usage(self) -> dict:
        body = self.get("/v1/usage", timeout=15).data
        if not isinstance(body, dict):
            raise ApiError("API returned an invalid usage report.")
        return body
