"""Transmission des en-tetes d'authentification a l'API, uniquement pendant la requete HTTP.

Deux en-tetes passent, chacun tel quel : X-Spavik-Api-Key et Authorization
quand son schema est Bearer. Le MCP ne lit pas leur contenu : l'API decide
si le Bearer porte une cle ou une session, et refuse deux cles differentes
(API_KEY_CONFLICT)."""

import re
from contextvars import ContextVar
from typing import Optional

import httpx
from .api import ApiError, ApiSpavik

# Un en-tete HTTP ne transporte que de l'ASCII imprimable : une autre cle ne
# peut pas partir, ce n'est pas une decision de droits.
CLE_TRANSMISSIBLE = re.compile(r"[!-~]+")
# Le User-Agent relaye finit dans les journaux de l'API : borne et imprimable.
MAX_USER_AGENT = 256
BEARER = re.compile(r"[Bb][Ee][Aa][Rr][Ee][Rr] +([!-~]*)")


def _user_agent(valeur: Optional[str]) -> Optional[str]:
    if valeur is None:
        return None
    propre = "".join(c for c in valeur if " " <= c <= "~")[:MAX_USER_AGENT].strip()
    return propre or None


class Requete:
    def __init__(self, api_key: Optional[str], user_agent: Optional[str] = None,
                 authorization: Optional[str] = None) -> None:
        self.api_key = api_key
        self.authorization = authorization
        self.user_agent = _user_agent(user_agent)
        self._transport: Optional[httpx.Client] = None
        self._client: Optional[ApiSpavik] = None

    @property
    def client(self) -> ApiSpavik:
        if self._client is None:
            if self.api_key and not CLE_TRANSMISSIBLE.fullmatch(self.api_key):
                raise ApiError("X-Spavik-Api-Key must contain printable ASCII characters only. "
                               "Nothing was sent.", status=401, code="API_KEY_INVALID")
            jeton = BEARER.fullmatch(self.authorization) if self.authorization is not None else None
            if self.authorization is not None and not (jeton and jeton.group(1)):
                raise ApiError("Authorization must be 'Bearer <API key>' in printable ASCII characters. "
                               "Nothing was sent.", status=401, code="API_KEY_INVALID")
            headers = {}
            if self.api_key is not None:
                headers["X-Spavik-Api-Key"] = self.api_key
            if self.authorization is not None:
                headers["Authorization"] = self.authorization
            self._transport = httpx.Client(headers=headers)
            # Aucun repli sur SPAVIK_API_KEY : seule la cle de cette requete passe.
            self._client = ApiSpavik(self._transport, user_agent=self.user_agent)
        return self._client

    def close(self) -> None:
        try:
            if self._transport is not None:
                self._transport.close()
        finally:
            self._client = None
            self._transport = None
            self.api_key = None
            self.authorization = None
            self.user_agent = None


requete_courante: ContextVar[Optional[Requete]] = ContextVar("spavik_request", default=None)


def exiger_cle() -> None:
    """Refuse sans lire les donnees quand la requete n'a pas de cle.

    L'API refuserait de toute facon une requete sans cle : la refuser ici ne
    decide d'aucun droit, et evite de convertir des megaoctets pour rien.
    Hors requete HTTP (tests avec un client impose), rien a verifier."""
    requete = requete_courante.get()
    if requete is not None and not requete.api_key and not requete.authorization:
        raise ApiError("no API key in this request, nothing was sent to the API.", status=401, code="AUTH_REQUIRED")


def client_for_request() -> ApiSpavik:
    requete = requete_courante.get()
    if requete is None:
        raise RuntimeError("Spavik tools require an HTTP request context.")
    return requete.client


class RelaisCredentials:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        api_key = next((v.decode("latin-1") for k, v in scope.get("headers", [])
                        if k.lower() == b"x-spavik-api-key"), None)
        authorization = next((v.decode("latin-1") for k, v in scope.get("headers", [])
                              if k.lower() == b"authorization"), None)
        # Seul le schema Bearer porte une cle pour l'API ; Basic et le reste
        # ne la concernent pas et restent ici.
        if authorization is not None and not authorization[:7].lower().startswith("bearer "):
            authorization = None
        user_agent = next((v.decode("latin-1") for k, v in scope.get("headers", [])
                           if k.lower() == b"user-agent"), None)
        requete = Requete(api_key, user_agent, authorization)
        token = requete_courante.set(requete)
        try:
            await self.app(scope, receive, send)
        finally:
            requete_courante.reset(token)
            requete.close()
