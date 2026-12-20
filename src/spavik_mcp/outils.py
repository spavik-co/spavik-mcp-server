"""Les treize outils, et ce qu'ils rendent a l'agent.

Tout ce que le modele lit est en anglais : descriptions, en-tetes de resultat,
messages de refus. Un serveur MCP s'adresse a des agents et a des utilisateurs
du monde entier, et l'API elle-meme parle anglais.

Deux partis pris se lisent ici.

Le cout d'abord : chaque outil facturable annonce son cout dans sa description,
la ou le modele le lit avant de choisir, et le redit dans son resultat avec le
solde restant.

Les donnees ensuite : le serveur tourne a distance, il ne lit pas le disque de
l'utilisateur. Un chemin de fichier n'a donc aucun sens ici, et il est refuse
avec l'explication. Les donnees voyagent dans l'appel : le contenu du fichier
(CSV avec en-tete, ou tableau JSON d'objets) pour l'entrainement, la prevision
et les lots ; quelques lignes en direct pour la prediction et les verites,
parce que scorer une ligne unique est le geste le plus courant.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from mcp.types import CallToolResult, TextContent

from .api import ApiSpavik, ApiError, DataError, Response, texte_sur
from .resultats import Result

from .relais import client_for_request, exiger_cle

# Au dela, l'agent passe le contenu en CSV, ou en JSON pour les objets imbriques.
MAX_INLINE_ROWS = 50


class Boite:
    """Le client Spavik limite a la requete HTTP en cours."""

    def __init__(self) -> None:
        self._client: Optional[ApiSpavik] = None  # tests may impose a client

    @property
    def client(self) -> ApiSpavik:
        if self._client is not None:
            return self._client
        return client_for_request()


def _donnees(contenu: Optional[str], quoi: str) -> str:
    """Le contenu d'un fichier de donnees, tel que l'agent l'a lu chez l'utilisateur."""
    exiger_cle()
    if not contenu or not contenu.strip():
        raise DataError(f"{quoi}: nothing to send. Pass the content of the file, "
                              "CSV text with a header row or a JSON array of objects.")
    if _ressemble_a_un_chemin(contenu):
        raise DataError(
            f"{quoi}: {contenu.strip()!r} looks like a file path. This server runs "
            "remotely and cannot read files on your machine: read the file yourself "
            "and pass its content, CSV text with a header row or a JSON array of objects."
        )
    return contenu


def _ressemble_a_un_chemin(texte: str) -> bool:
    t = texte.lstrip("\ufeff").strip()
    if t.startswith(("[", "{")):
        return False
    if "\n" in t or len(t) > 4096:
        return False
    return t.lower().endswith((".csv", ".tsv", ".txt", ".json")) or os.path.sep in t


def _lignes(inline: Optional[List[Dict[str, Any]]], contenu: Optional[str], quoi: str) -> Any:
    """Quelques lignes en direct, ou le contenu d'un fichier, pas les deux."""
    exiger_cle()
    if contenu and inline:
        raise DataError(f"{quoi}: pass either the rows or the file content, not both.")
    if contenu:
        return _donnees(contenu, quoi)
    if not inline:
        raise DataError(f"{quoi}: provide rows, or the content of a file in `data`.")
    if len(inline) > MAX_INLINE_ROWS:
        format_conseille = ("a JSON array in `data` to preserve nested features"
                            if quoi == "outcomes" else "CSV text in `data`, header row first")
        raise DataError(
            f"{quoi}: {len(inline)} rows inline, above the limit of {MAX_INLINE_ROWS}. "
            f"Pass them as {format_conseille}."
        )
    return inline


def _sortie(titre: str, corps: Dict[str, Any], cout: Optional[int] = 0,
            reste: Optional[int] = None, request_id: Optional[str] = None,
            response: Optional[Response] = None) -> CallToolResult:
    """Un resultat lisible par un modele : le fait d'abord, le detail ensuite."""
    # Le titre peut citer un message ou un nom venu de l'API : une ligne bornee.
    entete = [texte_sur(titre, 1000)]
    if cout is None:
        entete.append("cost: not reported by the API")
    elif cout:
        entete.append(f"cost: {cout} credit(s)")
    if reste is not None:
        entete.append(f"predictions remaining: {reste}")
    if request_id:
        entete.append(f"request_id: {request_id}")
    if response and response.idempotency_key:
        entete.append(f"idempotency_key: {response.idempotency_key}")
    texte = " | ".join(entete) + "\n" + json.dumps(corps, ensure_ascii=False, indent=2)
    return CallToolResult(
        content=[TextContent(type="text", text=texte)],
        structured_content=Result[dict](
            data=corps, error=None, request_id=request_id or (response.request_id if response else None),
            idempotency_key=response.idempotency_key if response else None,
            idempotent_replay=response.idempotent_replay if response else False,
            predictions_remaining=reste if reste is not None else (response.predictions_remaining if response else None),
            cost=cout,
        ).model_dump(),
    )


def _echec(exc: Exception) -> CallToolResult:
    """L'erreur reste isError, avec ses informations de reprise exploitables."""
    api = exc if isinstance(exc, ApiError) else None
    texte = erreur_lisible(exc)
    if api and api.outcome_unknown and api.code not in {"REQUEST_INTERRUPTED", "IDEMPOTENCY_RESPONSE_UNAVAILABLE"}:
        texte += (("\nOutcome uncertain. Retry only the identical request with the same idempotency key "
                   "within the API retention window; never use a new key.") if api.retryable and api.idempotency_key else
                  "\nOutcome uncertain. Do not retry with a new key. Contact support with the request ID.")
    if api and api.idempotency_key:
        texte += f"\nIdempotency key: {api.idempotency_key}"
    code = (api.code or "API_ERROR") if api else ("INVALID_INPUT" if isinstance(exc, DataError) else "MCP_ERROR")
    return CallToolResult(
        is_error=True, content=[TextContent(type="text", text=texte)],
        structured_content=Result[dict](
            data=None,
            error={"code": code, "message": texte, "http_status": (api.status or None) if api else None,
                   "retryable": api.retryable if api else False,
                   "retry_after_seconds": api.retry_after_seconds if api else None,
                   "outcome_unknown": api.outcome_unknown if api else not isinstance(exc, DataError)},
            request_id=api.request_id if api else None,
            idempotency_key=api.idempotency_key if api else None,
            idempotent_replay=False, predictions_remaining=None, cost=None,
        ).model_dump(),
    )


def erreur_lisible(exc: Exception) -> str:
    """Ce qu'un agent peut lire pour decider de la suite."""
    if isinstance(exc, DataError):
        return (f"Refused before sending: {exc}\n"
                "Nothing was sent and nothing was billed. Fix the data and try again.")
    if isinstance(exc, ApiError) and exc.code == "CREDITS_EXHAUSTED":
        return (f"Insufficient credits: {exc}\n"
                "Nothing was billed. Call account_usage for the remaining balance, then "
                "top up the account or send a smaller batch.")
    if isinstance(exc, ApiError) and (exc.status == 401 or exc.code in {"API_KEY_INVALID", "API_KEY_EXPIRED", "AUTH_REQUIRED", "TOKEN_INVALID", "ADMIN_KEY_CANNOT_PREDICT"}):
        return (f"Authentication refused: {exc}\n"
                "Send your API key as 'Authorization: Bearer <key>' or in the X-Spavik-Api-Key header.")
    if isinstance(exc, ApiError) and exc.code == "API_KEY_CONFLICT":
        return (f"Two different API keys: {exc}\n"
                "Nothing was sent to the engine. The Authorization and X-Spavik-Api-Key "
                "headers carry different keys; the user keeps only one of them in the client configuration.")
    if isinstance(exc, ApiError):
        detail = f" (code {exc.code})" if exc.code else ""
        message = f"API error{detail}: {exc}"
        if exc.code in {"REQUEST_INTERRUPTED", "IDEMPOTENCY_RESPONSE_UNAVAILABLE"}:
            message += "\nOutcome uncertain. Do not retry with a new key. Inspect the request log or contact support with the HTTP request ID."
        if exc.code == "TOO_MANY_COLUMNS":
            message += ("\nNothing was created. Keep the columns most likely to explain the "
                        "target: drop identifiers, free text, columns filled after the outcome "
                        "and near duplicates. On a sample that fits, evaluate_data with "
                        "explain=true ranks the remaining columns; ask the user before "
                        "dropping a column whose business meaning is unclear.")
        if exc.code == "QUOTA_MODELS_EXCEEDED":
            message += ("\nThe plan's model quota is reached. list_models shows the active "
                        "models; archive_model frees a slot (reversible with restore_model, "
                        "ask the user which one), or the user upgrades the plan.")
        return message
    return f"Error: {type(exc).__name__}: {exc}"
