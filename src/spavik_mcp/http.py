"""Streamable HTTP sans session ; Authorization (Bearer) et X-Spavik-Api-Key sont relayes vers l'API."""

from __future__ import annotations

import os

from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from . import __version__
from .relais import RelaisCredentials
from .serveur import mcp

# Par defaut, uniquement la machine locale : c'est ce que la specification
# demande d'un serveur qui n'est pas encore expose.
HOTES_PAR_DEFAUT = ["localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*"]


def _liste(nom: str, defaut: list[str]) -> list[str]:
    brut = os.environ.get(nom, "").strip()
    return [x.strip() for x in brut.split(",") if x.strip()] or defaut


# Reponses JSON seulement : rien a interpreter pour un navigateur, rien a
# garder en cache (un resultat d'outil appartient a la cle qui l'a demande).
ENTETES_SECURITE = [
    (b"x-content-type-options", b"nosniff"),
    (b"cache-control", b"no-store"),
]


class EntetesSecurite:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def envoyer(message):
            if message["type"] == "http.response.start":
                deja = {k.lower() for k, _ in message.get("headers", [])}
                message = {**message, "headers": [*message.get("headers", []),
                                                  *((k, v) for k, v in ENTETES_SECURITE if k not in deja)]}
            await send(message)

        await self.app(scope, receive, envoyer)


def creer_app():
    """L'application ASGI, a confier a uvicorn."""
    # Le SDK configure les journaux a INFO et, sans etat, signale la fin d'un
    # transport jetable a chaque requete ("Terminating session: None"). Ce
    # n'est pas une information, on garde ses avertissements.
    import logging
    logging.getLogger("mcp.server.streamable_http").setLevel(logging.WARNING)
    securite = TransportSecuritySettings(
        allowed_hosts=_liste("SPAVIK_MCP_ALLOWED_HOSTS", HOTES_PAR_DEFAUT),
        # Pas de client navigateur prevu : aucune origine n'est acceptee.
        allowed_origins=_liste("SPAVIK_MCP_ALLOWED_ORIGINS", []),
    )
    chemin = os.environ.get("SPAVIK_MCP_PATH", "/mcp")
    app = mcp.streamable_http_app(
        streamable_http_path=chemin,
        transport_security=securite,
        # Sans etat, comme promis : aucun identifiant de session, chaque requete
        # se suffit. Un redemarrage ou une seconde instance Cloud Run ne peut
        # donc pas repondre 404 "unknown or expired session ID" a un client qui
        # tenait une session de l'ancienne. Et des reponses JSON plutot qu'un
        # flux SSE : rien ici n'envoie de notification en cours d'appel.
        stateless_http=True,
        json_response=True,
    )

    async def sante(_: Request) -> JSONResponse:
        # Cloud Run et les equilibreurs veulent un point de vie ; la
        # specification ne le definit pas, il vit a cote du point MCP.
        # Pas /healthz : le frontal de Cloud Run reserve ce chemin et repond
        # 404 lui-meme, sans jamais joindre le conteneur.
        return JSONResponse({"status": "ok", "name": "spavik-mcp", "version": __version__})

    app.router.routes.insert(0, Route("/health", sante, methods=["GET"]))

    # Le point MCP vivait a la racine jusqu'a la 0.5.1, et des configurations
    # clientes la citent encore : la racine reste un alias du meme point.
    if chemin != "/":
        point = next(r for r in app.router.routes if getattr(r, "path", None) == chemin)
        app.router.routes.append(Route("/", endpoint=point.endpoint))

    return EntetesSecurite(RelaisCredentials(app))


app = creer_app()


def main() -> None:
    """Point d'entree : `spavik-mcp-http`."""
    import uvicorn

    uvicorn.run(
        "spavik_mcp.http:app",
        host=os.environ.get("SPAVIK_MCP_BIND", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8765")),
        # Derriere un equilibreur qui termine TLS, faire confiance aux
        # en-tetes X-Forwarded-* pour que le schema public reste https.
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("SPAVIK_MCP_TRUSTED_PROXIES", "127.0.0.1"),
        # Cloud Run et l'equilibreur journalisent deja chaque requete, avec
        # l'adresse vue par Google. Celle d'uvicorn viendrait d'un en-tete que
        # n'importe quel pair interne peut ecrire : on ne la journalise pas.
        access_log=False,
    )


if __name__ == "__main__":
    main()
