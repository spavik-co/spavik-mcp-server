"""Les outils MCP sont eprouves contre une API simulee locale au depot."""

from __future__ import annotations

import httpx
import pytest

from api_simulee import CLE, ApiSimulee
from spavik_mcp import serveur
from spavik_mcp.api import ApiSpavik


@pytest.fixture
def api(monkeypatch) -> ApiSimulee:
    faux = ApiSimulee()
    with httpx.Client(transport=httpx.MockTransport(faux), headers={"X-Spavik-Api-Key": CLE}) as transport:
        client = ApiSpavik(transport, base_url="http://api.test", sleep=lambda _: None)
        monkeypatch.setattr(serveur.boite, "_client", client)
        yield faux


@pytest.fixture
def churn_csv() -> str:
    """Le contenu d'une table, tel qu'un agent le passe apres l'avoir lu."""
    lignes = [
        "plan,seats,tickets_90d,churn",
        "pro,12,3,0", "free,1,9,1", "pro,40,1,0", "free,2,7,1",
        "team,8,2,0", "free,1,12,1", "pro,25,0,0", "team,6,5,1",
        "pro,18,1,0", "free,3,8,1", "team,11,2,0", "pro,30,4,0",
    ]
    # 120 lignes, comme les jeux de test de l'API : le minimum est de 100.
    return "\n".join(lignes[:1] + lignes[1:] * 10) + "\n"
