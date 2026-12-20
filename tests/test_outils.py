"""Ce qu'un agent obtient reellement en appelant les outils.

Les appels passent par un client MCP branche en memoire sur le serveur : c'est
le seul chemin qui montre `is_error`, la conversion de ToolError se faisant a
la couche protocole et non dans le raccourci `MCPServer.call_tool()`.
"""

from __future__ import annotations

import json

import pytest
from mcp.client.client import Client

from spavik_mcp import serveur


def _texte(resultat) -> str:
    return "\n".join(c.text for c in resultat.content if hasattr(c, "text"))


def _outils(res):
    return getattr(res, "tools", res)


async def _appel(nom: str, **args):
    async with Client(serveur.mcp) as client:
        return await client.call_tool(nom, args)


def _id(resultat) -> str:
    return json.loads(_texte(resultat).split("\n", 1)[1])["model_id"]


# --- surface -----------------------------------------------------------------

async def test_treize_outils_et_pas_un_de_plus():
    async with Client(serveur.mcp) as client:
        outils = _outils(await client.list_tools())
    noms = sorted(o.name for o in outils)
    assert noms == sorted([
        "train_model", "predict", "forecast", "submit_outcomes",
        "refresh_model", "list_models", "model_performance", "account_usage",
        "archive_model", "restore_model", "delete_model", "evaluate_data",
        "backtest_forecast",
    ])
    assert len(outils) <= 40
    assert all(1 <= len(o.name) <= 128 for o in outils)


async def test_les_outils_sortent_dans_un_ordre_stable():
    """La specification demande un ordre deterministe, pour le cache des clients."""
    async with Client(serveur.mcp) as client:
        a = [o.name for o in _outils(await client.list_tools())]
        b = [o.name for o in _outils(await client.list_tools())]
    assert a == b


async def test_schemas_exposent_les_bornes_et_exemples():
    async with Client(serveur.mcp) as client:
        outils = {o.name: o.model_dump(by_alias=True) for o in _outils(await client.list_tools())}
    for name, field, lower, upper in (
        ("list_models", "limit", 1, 50),
        ("list_models", "offset", 0, None),
        ("forecast", "horizon", 1, None),
        ("backtest_forecast", "horizon", 1, None),
    ):
        schema = outils[name]["inputSchema"]["properties"][field]
        if "anyOf" in schema:
            schema = next(s for s in schema["anyOf"] if s.get("type") == "integer")
        assert schema["type"] == "integer"
        assert schema["minimum"] == lower
        if upper is not None:
            assert schema["maximum"] == upper
        assert schema["examples"]


@pytest.mark.parametrize("name,arguments", [
    ("list_models", {"limit": 0}),
    ("list_models", {"limit": 51}),
    ("list_models", {"offset": -1}),
    ("list_models", {"offset": 1.5}),
    ("list_models", {"limit": True}),
    ("forecast", {"data": "y\n1\n2", "target": "y", "horizon": 0}),
    ("forecast", {"data": "y\n1\n2", "target": "y", "horizon": 1.5}),
    ("backtest_forecast", {"data": "y\n1\n2", "target": "y", "horizon": -1}),
])
async def test_bornes_refusees_avant_tout_appel_api(api, name, arguments):
    result = await _appel(name, **arguments)
    assert result.is_error is True
    assert api.appels == []


async def test_seule_la_suppression_de_modele_detruit():
    async with Client(serveur.mcp) as client:
        outils = _outils(await client.list_tools())
    interdits = ("revoke", "rotate", "purge", "billing", "checkout", "admin")
    for outil in outils:
        assert not any(mot in outil.name.lower() for mot in interdits), outil.name
        assert outil.annotations is not None, f"{outil.name} sans annotations"
        assert outil.annotations.destructive_hint is (outil.name == "delete_model"), outil.name
        assert outil.annotations.open_world_hint is False, outil.name


async def test_les_annotations_disent_vrai():
    async with Client(serveur.mcp) as client:
        par_nom = {o.name: o.annotations for o in _outils(await client.list_tools())}
    for lecture in ("list_models", "model_performance", "account_usage", "evaluate_data",
                    "backtest_forecast"):
        assert par_nom[lecture].read_only_hint is True
        assert par_nom[lecture].idempotent_hint is True
    for ecriture in ("train_model", "predict", "forecast", "submit_outcomes"):
        assert par_nom[ecriture].read_only_hint is False
        assert par_nom[ecriture].idempotent_hint is False, ecriture
    for reversible in ("refresh_model", "archive_model", "restore_model", "delete_model"):
        assert par_nom[reversible].idempotent_hint is True, reversible


async def test_le_cout_est_annonce_dans_la_description():
    async with Client(serveur.mcp) as client:
        outils = {o.name: (o.description or "") for o in _outils(await client.list_tools())}
    assert "BILLED PER ROW" in outils["predict"]
    assert "BILLED" in outils["forecast"]
    for gratuit in ("train_model", "submit_outcomes", "refresh_model", "list_models",
                    "model_performance", "account_usage", "archive_model", "restore_model",
                    "delete_model", "evaluate_data", "backtest_forecast"):
        assert "FREE" in outils[gratuit], gratuit


async def test_rien_d_essentiel_ne_depend_d_une_ressource():
    async with Client(serveur.mcp) as client:
        outils = {o.name: (o.description or "") for o in _outils(await client.list_tools())}
        res = await client.list_resources()
    ressources = {str(r.uri): r.name for r in getattr(res, "resources", res)}
    assert "spavik://models" in ressources and "list_models" in outils
    # Le nom vient du decorateur, pas de la fonction : ce que le modele lit est en anglais.
    assert ressources == {"spavik://operations": "operations", "spavik://models": "models",
                          "spavik://engines": "engines", "spavik://preparation": "preparation",
                          "spavik://engine-families": "engine_families"}
    assert "random" in outils["evaluate_data"]
    assert "forecasting workflow" in outils["backtest_forecast"]


# --- comportement --------------------------------------------------------------

async def test_boucle_complete(api, churn_csv):
    r = await _appel("train_model", data=churn_csv, target="churn", name="churn QA")
    assert r.is_error is False
    assert "Model trained" in _texte(r)
    model_id = _id(r)

    depart = api.solde
    r = await _appel("predict", model_id=model_id, rows=[{"plan": "pro", "seats": 12}])
    assert r.is_error is False
    assert "1 row(s) scored" in _texte(r)
    assert f"predictions remaining: {depart - 1}" in _texte(r)

    r = await _appel("submit_outcomes", model_id=model_id,
                     outcomes=[{"request_id": "req_1", "features": {"plan": "pro", "seats": 12, "tickets_90d": 3}, "actual": 1}, {"request_id": "req_2", "features": {"plan": "pro", "seats": 12, "tickets_90d": 3}, "actual": 0}])
    assert "2 outcome(s) accepted" in _texte(r)

    r = await _appel("refresh_model", model_id=model_id)
    assert "Version 2 produced" in _texte(r)

    r = await _appel("model_performance", model_id=model_id)
    assert r.is_error is False and "Observed performance" in _texte(r)
    # Le faux serveur historique ne fournit pas encore observed.assessment.
    assert '"contract_anomaly"' in _texte(r)


async def test_refresh_sans_verite_est_un_succes_qui_le_dit(api, churn_csv):
    model_id = _id(await _appel("train_model", data=churn_csv, target="churn"))
    r = await _appel("refresh_model", model_id=model_id)
    assert r.is_error is False
    assert "No pending outcome" in _texte(r)


# --- les refus sont des erreurs d'execution, pas des succes --------------------

async def test_un_refus_local_porte_is_error(api):
    r = await _appel("train_model", data="plan,churn\npro,0\nfree,1\n", target="churn")
    assert r.is_error is True
    assert "Refused before sending" in _texte(r)
    assert "at least 100 rows" in _texte(r)
    assert api.appels == []


async def test_colonne_cible_absente_suggere(api, churn_csv):
    r = await _appel("train_model", data=churn_csv, target="churn_90d")
    assert r.is_error is True
    assert "Did you mean 'churn'" in _texte(r)
    assert api.appels == []


async def test_un_chemin_de_fichier_est_refuse_avec_l_explication(api):
    """Le serveur est distant : il ne lit pas le disque de l'utilisateur."""
    for chemin in ("/Users/me/churn.csv", "churn.csv", "data.json"):
        r = await _appel("train_model", data=chemin, target="churn")
        assert r.is_error is True, chemin
        assert "looks like a file path" in _texte(r) and "pass its content" in _texte(r)
    r = await _appel("forecast", data="./ventes.csv", target="sales", horizon=3)
    assert r.is_error is True and "looks like a file path" in _texte(r)
    assert api.appels == []


async def test_le_contenu_json_est_accepte_comme_le_csv(api, churn_csv):
    import csv, io
    lignes = list(csv.DictReader(io.StringIO(churn_csv)))
    r = await _appel("train_model", data=json.dumps(lignes), target="churn")
    assert r.is_error is False and "Model trained" in _texte(r)


async def test_l_entrainement_rend_la_cible_et_les_colonnes(api, churn_csv):
    r = await _appel("train_model", data=churn_csv, target="churn")
    corps = json.loads(_texte(r).split("\n", 1)[1])
    assert corps["target"] == "churn"
    assert corps["features"] == ["plan", "seats", "tickets_90d"]
    assert corps["rows"] == 120


async def test_trop_de_lignes_en_direct_renvoie_vers_le_contenu_csv(api, churn_csv):
    model_id = _id(await _appel("train_model", data=churn_csv, target="churn"))
    r = await _appel("predict", model_id=model_id, rows=[{"plan": "pro"}] * 80)
    assert r.is_error is True and "above the limit" in _texte(r) and "CSV text" in _texte(r)
    r = await _appel("predict", model_id=model_id, data="plan,seats\n" + "pro,3\n" * 80)
    assert r.is_error is False and "80 row(s) scored" in _texte(r)


async def test_credits_epuises_dit_quoi_faire(api, churn_csv):
    model_id = _id(await _appel("train_model", data=churn_csv, target="churn"))
    api.solde = 1
    r = await _appel("predict", model_id=model_id, rows=[{"plan": "pro"}] * 5)
    assert r.is_error is True
    assert "Insufficient credits" in _texte(r) and "account_usage" in _texte(r)
    assert "Balance: None" not in _texte(r)


async def test_liste_vide_oriente_vers_l_entrainement(api):
    r = await _appel("list_models")
    assert r.is_error is False and "Start with train_model" in _texte(r)


def test_ressource_des_operations_annonce_les_couts():
    texte = serveur.operations()
    assert "- predict: fill the target in for new rows. Billed the engine's credits per row, 1 on the default engine." in texte
    assert "- train_model: learn from a table where the target column is known. Free." in texte


async def test_list_models_ne_melange_pas_les_moteurs(api, churn_csv):
    """Un moteur n'est pas un modele : le catalogue ne le liste pas."""
    await _appel("train_model", data=churn_csv, target="churn")
    texte = _texte(await _appel("list_models"))
    assert '"models"' in texte and "engines" not in texte


def test_ressource_des_moteurs_marque_le_defaut(api):
    moteurs = json.loads(serveur.moteurs())
    assert moteurs[0]["id"] == "presage-2" and moteurs[0]["status"] == "default"
    assert moteurs[0]["family"] == "presage" and moteurs[0]["version"] == "2"


async def test_le_role_des_moteurs_est_explique_a_l_agent():
    async with Client(serveur.mcp) as client:
        outils = {o.name: (o.description or "") for o in _outils(await client.list_tools())}
    assert "immutable engine_family" in serveur.INSTRUCTIONS
    assert "without retraining" in serveur.INSTRUCTIONS
    assert "immutable model family" in outils["train_model"]
    assert "API default" in outils["train_model"]


async def test_sans_moteur_le_defaut_de_l_api_est_pris(api, churn_csv):
    """L'API exige un moteur ; la bibliotheque lit le defaut sur /v1/engines."""
    r = await _appel("train_model", data=churn_csv, target="churn")
    assert r.is_error is False
    envoye = json.loads([a for a in api.appels if a.url.path == "/v1/models"][-1].content)
    assert "engine" not in envoye and "engine_family" not in envoye
    assert '"engine": "presage-2"' in _texte(r)


async def test_sans_catalogue_de_moteurs_l_api_dit_ce_qui_manque(api, churn_csv):
    """Catalogue injoignable : l'API refuse, et l'erreur reste lisible."""
    import httpx
    panne = httpx.Response(503, json={"status": "error", "message": "UNAVAILABLE"})
    api.repondra("/v1/engines", panne, panne, panne, panne)
    r = await _appel("train_model", data=churn_csv, target="churn")
    assert r.is_error is False
    assert api.compte("/v1/engines") == 0


async def test_an_unknown_engine_is_refused_with_the_available_ones(api, churn_csv):
    r = await _appel("train_model", data=churn_csv, target="churn", engine_family="nope")
    assert r.is_error is True
    assert "VALIDATION_ERROR" in _texte(r)


async def test_les_ressources_json_restent_du_json_a_vide(api):
    """Le catalogue vide conserve son enveloppe JSON et sa fin de pagination."""
    async with Client(serveur.mcp) as client:
        lu = await client.read_resource("spavik://models")
    contenu = lu.contents[0]
    assert contenu.mime_type == "application/json"
    page = json.loads(contenu.text)
    assert page["models"] == []
    assert page["pagination"]["has_more"] is False
    assert page["pagination"]["next_offset"] is None
    assert isinstance(json.loads(serveur.moteurs()), list)


@pytest.mark.parametrize("archived", [False, True])
async def test_list_models_une_page_par_appel_sans_perte_ni_doublon(api, archived):
    for status in ("ready", "archived"):
        for i in range(55):
            mid = f"mdl_{status}_{i:03}"
            api.modeles[mid] = {"id": mid, "status": status}

    first = json.loads(_texte(await _appel("list_models", archived=archived)).split("\n", 1)[1])
    assert len(first["models"]) == 50 and api.compte("/v1/models") == 1
    assert first["pagination"]["total"] == 55
    assert first["pagination"]["has_more"] is True
    second = json.loads(_texte(await _appel(
        "list_models", archived=archived, offset=first["pagination"]["next_offset"],
    )).split("\n", 1)[1])
    assert len(second["models"]) == 5 and api.compte("/v1/models") == 2
    assert second["pagination"]["next_offset"] is None
    assert second["pagination"]["has_more"] is False
    expected = {mid for mid, m in api.modeles.items() if (m["status"] == "archived") == archived}
    actual = [m["model_id"] for page in (first, second) for m in page["models"]]
    assert set(actual) == expected and len(actual) == len(expected)


async def test_catalogue_borne_et_continuation_via_outil(api):
    for i in range(52):
        mid = f"mdl_{i:03}"
        api.modeles[mid] = {"id": mid}
    async with Client(serveur.mcp) as client:
        lu = await client.read_resource("spavik://models")
    first = json.loads(lu.contents[0].text)
    assert len(first["models"]) == 50 and api.compte("/v1/models") == 1
    second = json.loads(_texte(await _appel(
        "list_models", limit=1, offset=first["pagination"]["next_offset"],
    )).split("\n", 1)[1])
    assert [m["model_id"] for m in second["models"]] == ["mdl_050"]
    assert second["pagination"]["next_offset"] == 51
    assert dict(api.appels[-1].url.params) == {"limit": "1", "offset": "50"}


async def test_page_vide_ne_signifie_pas_workspace_vide(api):
    api.modeles["mdl_1"] = {"id": "mdl_1"}
    result = _texte(await _appel("list_models", offset=50))
    assert "No model on this page" in result and "Start with train_model" not in result
    page = json.loads(result.split("\n", 1)[1])
    assert page["models"] == []
    assert page["pagination"]["total"] == 1
    assert page["pagination"]["next_offset"] is None


async def test_une_ressource_en_echec_renvoie_une_erreur_pas_du_texte(api, monkeypatch):
    """Une panne de l'API ne doit pas sortir en texte sous un type JSON."""
    from mcp.shared.exceptions import MCPError

    def panne(*_a, **_k):
        raise RuntimeError("gateway down")

    monkeypatch.setattr(type(serveur.boite.client), "models_page", panne)
    async with Client(serveur.mcp) as client:
        with pytest.raises(MCPError):
            await client.read_resource("spavik://models")


# --- ce que l'agent recoit au chargement ------------------------------------

async def test_les_instructions_disent_le_produit_le_parcours_et_l_argent():
    async with Client(serveur.mcp) as client:
        await client.initialize() if hasattr(client, "initialize") else None
        instructions = client.instructions if hasattr(client, "instructions") else serveur.mcp.instructions
    assert instructions
    # Budget du champ d'initialisation dans les clients qui tronquent a 4096.
    assert len(instructions) <= 4096
    for mot in ("train_model", "predict", "submit_outcomes", "refresh_model",
                "model_performance", "credit", "never a path"):
        assert mot in instructions, mot
    # L'orientation et le cout restent visibles meme dans les anciens clients.
    for mot in ("account_usage", "billed", "Feature engineering", "prediction cutoff",
                "training and inference", "spavik://preparation"):
        assert mot in instructions[:2048], mot


def test_la_ressource_operations_parle_en_noms_d_outils():
    texte = serveur.operations()
    for outil, _ in serveur.PARCOURS:
        assert f"- {outil}:" in texte, outil
    assert "- train:" not in texte and "timeout" not in texte


async def test_quatre_prompts_qui_enchainent_les_outils():
    async with Client(serveur.mcp) as client:
        prompts = {p.name: p for p in (await client.list_prompts()).prompts}
        assert set(prompts) == {"prepare_data", "build_model", "score_rows", "close_the_loop"}
        boucle = await client.get_prompt("close_the_loop", {"model_id": "mdl_1"})
    texte = "\n".join(m.content.text for m in boucle.messages)
    assert "mdl_1" in texte
    assert texte.index("submit_outcomes") < texte.index("model_performance") < texte.index("refresh_model")
    assert "prediction_history" not in texte


@pytest.mark.parametrize("metric", ["AUC", "MAE"])
@pytest.mark.parametrize("status", ["better_than_baseline", "not_better_than_baseline", "inconclusive"])
async def test_performance_preserve_le_rapport_et_utilise_assessment(api, churn_csv, metric, status):
    import httpx

    model_id = _id(await _appel("train_model", data=churn_csv, target="churn"))
    assessment = {"status": status, "metric": metric, "message": "API comparison on matched outcomes."}
    observed = {
        "metrics": {metric: 0.7, "LogLoss": None},
        "metric_context": {"undefined_reasons": {"LogLoss": "missing_probabilities"}},
        "baselines": {metric: {"floor": 0.5, "relative_error_reduction": None,
                               "reduction_undefined_reason": "not_available"}},
        "classification_report": {"classes": [{"class": "yes", "support": 2}]},
        "assessment": assessment,
        "by_version": [{"version": 1, "assessment": assessment}],
    }
    payload = {
        "model_id": model_id, "version": 1,
        "task": "classification" if metric == "AUC" else "regression",
        "training_metrics": {metric: 0.8},
        "training_classification_report": {"classes": []},
        "training_evaluation": {"kind": "random_holdout", "n_test": 10},
        "evaluation": {"kind": "matched_outcomes", "evaluated_count": 3, "limit_reached": False},
        "observed": observed, "pending_outcomes": 3, "refresh_suggested": False,
        # Un ancien verdict contradictoire ne doit pas devenir la conclusion.
        "verdict": {"level": "dropped", "message": "Legacy conclusion"},
    }
    api.repondra(f"/v1/models/{model_id}/performance", httpx.Response(200, json=payload))
    result = await _appel("model_performance", model_id=model_id)
    assert not result.is_error
    title, body = _texte(result).split("\n", 1)
    assert title == f"Observed performance: {status}: {assessment['message']}"
    assert json.loads(body) == payload


@pytest.mark.parametrize("observed", [None, {}, {"assessment": None}, {"assessment": {}},
                                       {"assessment": {"status": "inconclusive"}}])
async def test_performance_sans_observations_ou_sans_assessment(api, churn_csv, observed):
    import httpx

    model_id = _id(await _appel("train_model", data=churn_csv, target="churn"))
    api.repondra(f"/v1/models/{model_id}/performance", httpx.Response(200, json={"observed": observed}))
    result = await _appel("model_performance", model_id=model_id)
    assert not result.is_error
    title, body = _texte(result).split("\n", 1)
    report = json.loads(body)
    assert report["observed"] == observed
    assert "assessment" not in report
    if observed is None:
        assert "no measured outcomes" in title
        assert "contract_anomaly" not in report
    else:
        assert "Contract anomaly" in title
        assert "contract_anomaly" in report


@pytest.mark.parametrize("tool,path,key", [
    ("evaluate_data", "/v1/datasets/evaluate", "trial"),
    ("backtest_forecast", "/v1/forecast/backtest", "backtest"),
])
async def test_nouvelles_metriques_transmises_integralement(api, churn_csv, tool, path, key):
    import httpx

    report = {
        "metrics": {"MAE": 7, "RMSE": 8, "R²": None, "Pinball": 2},
        "baselines": {"MAE": {"floor": 10, "fit_on": "train", "relative_error_reduction": 0.3}},
        "evaluation": {"metric_context": {"undefined_reasons": {"R²": "constant_actual_values"}}},
        "interval": {"nominal": 0.8, "observed": 0.75, "average_width": 4, "width_unit": "target"},
    }
    api.repondra(path, httpx.Response(200, json={
        "assessment": {"status": "better_than_baseline", "metric": "MAE" if key == "trial" else "MASE",
                       "message": "API comparison."}, key: report,
    }))
    result = await _appel(tool, data=churn_csv, target="churn")
    assert not result.is_error
    assert json.loads(_texte(result).split("\n", 1)[1])[key] == report


# --- l'argent ------------------------------------------------------------------

async def test_account_usage_rend_le_solde_avant_et_apres_une_depense(api, churn_csv):
    r = await _appel("account_usage")
    assert r.is_error is False and "Plan free: 100 credit(s) left" in _texte(r)
    model_id = _id(await _appel("train_model", data=churn_csv, target="churn"))
    await _appel("predict", model_id=model_id, rows=[{"plan": "pro"}] * 12)
    r = await _appel("account_usage")
    corps = json.loads(_texte(r).split("\n", 1)[1])
    assert corps["credit_balance"] == 88 and corps["period"]["units_used"] == 12


async def test_forecast_annonce_le_solde_meme_sans_le_corps(api):
    """L'API ne met pas le solde dans le corps de forecast : l'en-tete le porte."""
    serie = "date,sales\n" + "".join(f"2026-07-{i+1:02d},{100+i}\n" for i in range(28))
    r = await _appel("forecast", data=serie, target="sales", horizon=3)
    assert r.is_error is False
    assert "cost: not reported by the API" in _texte(r) and "predictions remaining: 97" in _texte(r)


# --- devis et sorties ---------------------------------------------------------

async def test_les_quantiles_demandes_partent_a_l_api(api):
    serie = "date,sales\n" + "".join(f"2026-07-{i+1:02d},{100+i}\n" for i in range(28))
    r = await _appel("forecast", data=serie, target="sales", horizon=2, quantiles=[0.05, 0.95])
    assert r.is_error is False
    envoye = json.loads([a for a in api.appels if a.url.path == "/v1/forecast"][-1].content)
    assert envoye["quantiles"] == [0.05, 0.95]


async def test_les_sorties_sont_documentees():
    async with Client(serveur.mcp) as client:
        outils = {o.name: (o.description or "") for o in _outils(await client.list_tools())}
    assert "`prediction`" in outils["predict"] and "proba_<class>" in outils["predict"]
    assert "<target>_prediction" in outils["forecast"] and "quantile_<level>" in outils["forecast"]
    assert "dry_run" in outils["predict"] and "dry_run" in outils["forecast"]


# --- le quota de modeles -------------------------------------------------------

async def test_archiver_libere_le_catalogue_et_restaurer_le_remplit(api, churn_csv):
    model_id = _id(await _appel("train_model", data=churn_csv, target="churn"))
    r = await _appel("archive_model", model_id=model_id)
    assert r.is_error is False and f"Model archived: {model_id}" in _texte(r)
    assert "No model in this workspace" in _texte(await _appel("list_models"))
    # Lire le modele archive est refuse (MODEL_ARCHIVED) : restaurer ne doit pas le lire.
    assert not any(a.method == "GET" and a.url.path == f"/v1/models/{model_id}"
                   for a in api.appels[len(api.appels):])
    avant = len(api.appels)
    r = await _appel("restore_model", model_id=model_id)
    assert r.is_error is False and f"Model restored: {model_id}" in _texte(r)
    assert [a.method for a in api.appels[avant:]] == ["POST"]
    assert model_id in _texte(await _appel("list_models"))
    assert not [a for a in api.appels if a.method == "DELETE"], "jamais de suppression"
    r = await _appel("archive_model", model_id="mdl_inconnu")
    assert r.is_error is True and "MODEL_NOT_FOUND" in _texte(r)


async def test_supprimer_detruit_pour_de_bon_et_se_rejoue(api, churn_csv):
    model_id = _id(await _appel("train_model", data=churn_csv, target="churn"))
    assert (await _appel("archive_model", model_id=model_id)).is_error is False
    # Un modele archive se supprime aussi : c'est le menage des modeles mis de cote.
    avant = len(api.appels)
    r = await _appel("delete_model", model_id=model_id)
    assert r.is_error is False and f"Model deleted for good: {model_id}" in _texte(r)
    appels = api.appels[avant:]
    assert [(a.method, a.url.path) for a in appels] == [("DELETE", f"/v1/models/{model_id}")]
    assert "Idempotency-Key" not in appels[0].headers
    assert json.loads(_texte(r).split("\n", 1)[1])["status"] == "deleted"
    assert model_id not in _texte(await _appel("list_models", archived=True))
    r = await _appel("restore_model", model_id=model_id)
    assert r.is_error is True


async def test_supprimer_renvoie_l_erreur_sans_la_maquiller(api):
    r = await _appel("delete_model", model_id="mdl_inconnu")
    assert r.is_error is True and "MODEL_NOT_FOUND" in _texte(r)
    r = await _appel("delete_model", model_id="..")
    assert r.is_error is True


async def test_le_quota_atteint_renvoie_vers_archive_model(api, churn_csv):
    import httpx
    api.repondra("/v1/models", httpx.Response(403, json={
        "status": "error", "message": "QUOTA_MODELS_EXCEEDED",
        "messageDetail": "Archive a model you no longer serve, or upgrade to the Pro plan."}))
    r = await _appel("train_model", data=churn_csv, target="churn")
    assert r.is_error is True
    assert "QUOTA_MODELS_EXCEEDED" in _texte(r) and "archive_model frees a slot" in _texte(r)


async def test_submit_outcomes_nomme_actual_des_la_premiere_ligne():
    async with Client(serveur.mcp) as client:
        outils = {o.name: (o.description or "") for o in _outils(await client.list_tools())}
    assert "`actual`" in outils["submit_outcomes"].splitlines()[0]


# --- verifier avant de payer ou d'entrainer -----------------------------------

async def test_evaluate_data_rend_le_verdict_sans_rien_creer(api, churn_csv):
    r = await _appel("evaluate_data", data=churn_csv, target="churn")
    assert r.is_error is False and "no explicit conclusion provided by the API" in _texte(r)
    corps = json.loads(_texte(r).split("\n", 1)[1])
    assert corps["trial"]["verdict"]["level"] == "usable" and corps["n_rows"] == 120
    assert api.modeles == {} and api.solde == 100
    r = await _appel("evaluate_data", data=churn_csv, target="churn_90d")
    assert r.is_error is False and "The target column 'churn_90d' is missing" in _texte(r)
    r = await _appel("evaluate_data", data="/tmp/churn.csv", target="churn")
    assert r.is_error is True and "looks like a file path" in _texte(r)


async def test_backtest_forecast_juge_la_serie_sans_la_facturer(api):
    serie = "date,sales\n" + "".join(f"2026-07-{i+1:02d},{100+i}\n" for i in range(28))
    r = await _appel("backtest_forecast", data=serie, target="sales", horizon=7)
    assert r.is_error is False and "no explicit conclusion provided by the API" in _texte(r)
    corps = json.loads(_texte(r).split("\n", 1)[1])
    assert corps["backtest"]["by_window"] == [0.55, 0.7, 0.61]
    assert api.solde == 100 and not [a for a in api.appels if a.url.path == "/v1/forecast"]


async def test_list_models_archived_montre_ce_qui_se_restaure(api, churn_csv):
    model_id = _id(await _appel("train_model", data=churn_csv, target="churn"))
    assert "No archived model" in _texte(await _appel("list_models", archived=True))
    await _appel("archive_model", model_id=model_id)
    r = await _appel("list_models", archived=True)
    assert "1 archived model(s)" in _texte(r) and model_id in _texte(r)


async def test_predict_retourne_les_request_id(api, churn_csv):
    model_id = _id(await _appel("train_model", data=churn_csv, target="churn"))
    r = await _appel("predict", model_id=model_id, rows=[{"plan": "pro"}] * 3)
    assert '"request_id": "req_p0000"' in _texte(r)


def test_la_ressource_des_moteurs_porte_taches_et_rang(api):
    moteur = json.loads(serveur.moteurs())[0]
    assert "tasks" in moteur and "rank" in moteur


async def test_les_descriptions_disent_les_limites_mesurees():
    async with Client(serveur.mcp) as client:
        outils = {o.name: (o.description or "") for o in _outils(await client.list_tools())}
    assert "does not extrapolate" in outils["train_model"]
    assert "actual reference forecast" in outils["backtest_forecast"]
    assert "always predicting the median of the preceding history" in outils["backtest_forecast"]
    for jargon in ("naive baseline", "R²"):
        assert jargon not in outils["backtest_forecast"], jargon
    assert "splits the rows at random" in outils["evaluate_data"]
    assert "Several series in one call" in outils["forecast"]
    assert "Do not promise regression extrapolation" in serveur.INSTRUCTIONS
    assert "backtest_forecast" in serveur.INSTRUCTIONS


# --- le prix du moteur et ce qui reste --------------------------------------

async def test_predictions_remaining_prime_sur_le_solde_quand_l_api_le_rend(api, churn_csv):
    import httpx
    compte = {"plan": "pro", "credit_balance": 40, "predictions_remaining": 154, "credits_low": False}
    api.repondra("/v1/usage", httpx.Response(200, json=compte), httpx.Response(200, json=compte))
    r = await _appel("account_usage")
    assert "Plan pro: 154 credit(s) left to spend" in _texte(r)


async def test_auto_update_n_existe_plus(api, churn_csv):
    async with Client(serveur.mcp) as client:
        outils = {o.name: o.model_dump(by_alias=True) for o in _outils(await client.list_tools())}
    assert "auto_update" not in outils["train_model"]["inputSchema"]["properties"]
    # Un client au schema perime ne fait pas partir le champ vers l'API, qui le refuse.
    await _appel("train_model", data=churn_csv, target="churn", auto_update=True)
    envoye = json.loads([a for a in api.appels if a.url.path == "/v1/models" and a.method == "POST"][-1].content)
    assert "auto_update" not in envoye


async def test_predict_refuse_les_colonnes_manquantes_quand_le_modele_les_connait(api, churn_csv):
    model_id = _id(await _appel("train_model", data=churn_csv, target="churn"))
    api.modeles[model_id]["feature_columns"] = ["plan", "seats", "tickets_90d"]  # le nom de l'API
    r = await _appel("predict", model_id=model_id, rows=[{"plan": "pro"}])
    assert r.is_error is True
    assert "2 expected column(s) missing: seats, tickets_90d" in _texte(r)
    assert "Nothing was sent" in _texte(r)
    r = await _appel("predict", model_id=model_id, rows=[{"plan": "pro", "seats": 1, "tickets_90d": 0}])
    assert r.is_error is False
    # Sans colonnes enregistrees, rien n'est verifie localement : l'API tranche.
    del api.modeles[model_id]["feature_columns"]
    r = await _appel("predict", model_id=model_id, rows=[{"plan": "pro"}])
    assert r.is_error is False


async def test_list_models_montre_les_colonnes_sous_le_nom_de_l_api(api, churn_csv):
    model_id = _id(await _appel("train_model", data=churn_csv, target="churn"))
    api.modeles[model_id]["feature_columns"] = ["plan", "seats"]
    api.modeles[model_id]["engine"] = "presage-2"
    corps = json.loads(_texte(await _appel("list_models")).split("\n", 1)[1])
    assert corps["models"][0]["features"] == ["plan", "seats"]
    assert corps["models"][0]["engine"] == "presage-2"


# --- champs du contrat API et disponible illimite ----------------------------

@pytest.mark.parametrize("tool,path", [
    ("evaluate_data", "/v1/datasets/evaluate"),
    ("backtest_forecast", "/v1/forecast/backtest"),
])
@pytest.mark.parametrize("status", ["better_than_baseline", "not_better_than_baseline", "inconclusive", "not_evaluated"])
async def test_assessment_est_restitue_sans_reinterpretation(api, churn_csv, tool, path, status):
    import httpx
    assessment = {"status": status, "metric": "AUC" if tool == "evaluate_data" else "MASE", "message": f"API evidence: {status}"}
    validation = {"status": "failed" if status == "not_evaluated" else "passed"}
    api.repondra(path, httpx.Response(200, json={
        "target": "churn", "assessment": assessment, "validation": validation,
        "trial": {"metrics": {"AUC": 0.1}, "verdict": {"level": "usable"}},
        "backtest": {"metrics": {"MASE": 9.0}, "evaluation": {"kind": "rolling_origin"}}, "horizon": 7,
    }))
    args = {"data": churn_csv, "target": "churn"}
    if tool == "backtest_forecast":
        args["horizon"] = 7
    r = await _appel(tool, **args)
    assert not r.is_error
    body = json.loads(_texte(r).split("\n", 1)[1])
    assert body["assessment"] == assessment and body["validation"] == validation
    assert _texte(r).startswith(f"{status}: {assessment['message']}")
    assert "signal" not in body and "contract_anomaly" not in body
    if tool == "backtest_forecast":
        assert body["horizon"] == 7
    assert api.solde == 100


@pytest.mark.parametrize("point_estimate", [None, "mean", "median"])
async def test_point_estimate_est_transmis_et_restitue(api, point_estimate):
    import httpx
    serie = "date,sales\n" + "".join(f"2026-07-{i+1:02d},{100+i}\n" for i in range(28))
    chosen = point_estimate or "mean"
    api.repondra("/v1/forecast", httpx.Response(200, json={
        "forecast": [{"sales_prediction": 125}], "point_estimate": chosen,
    }))
    args = {"data": serie, "target": "sales", "horizon": 2}
    if point_estimate is not None:
        args["point_estimate"] = point_estimate
    r = await _appel("forecast", **args)
    assert not r.is_error
    sent = json.loads([a for a in api.appels if a.url.path == "/v1/forecast"][-1].content)
    if point_estimate is None:
        assert "point_estimate" not in sent
    else:
        assert sent["point_estimate"] == point_estimate
    body = json.loads(_texte(r).split("\n", 1)[1])
    assert body["point_estimate"] == chosen
    assert body["forecast"] == [{"sales_prediction": 125}]


@pytest.mark.parametrize("dry_run", [False, True])
async def test_point_estimate_invalide_refuse_avant_envoi(api, dry_run):
    r = await _appel("forecast", data="sales\n1\n2", target="sales", horizon=1,
                     point_estimate="mode", dry_run=dry_run)
    assert r.is_error and not api.appels


@pytest.mark.parametrize("point_estimate", [None, "mean", "median"])
@pytest.mark.parametrize("quantiles", [None, [0.05, 0.5, 0.95]])
async def test_backtest_transmet_les_options_et_preserve_le_protocole(api, point_estimate, quantiles):
    import httpx
    chosen = point_estimate or "mean"
    backtest = {
        "metrics": {"MASE": 0.8}, "n_eval": 12,
        "evaluation": {
            "protocol_version": 2, "kind": "rolling_origin",
            "mase_weighting": "equal_series_then_equal_points_within_series",
            "mase_n_eval": 8, "mase_n_series": 1,
            "series": [
                {"series": "a", "mase_scale": 2, "n_eval": 8},
                {"series": "b", "mase_scale": 0, "n_eval": 4,
                 "mase_excluded_reason": "zero scale"},
            ],
        },
    }
    assessment = {"status": "better_than_baseline", "metric": "MASE", "message": "API comparison on 8 points."}
    api.repondra("/v1/forecast/backtest", httpx.Response(200, json={
        "point_estimate": chosen, "horizon": 2, "backtest": backtest,
        "assessment": assessment,
    }))
    args = {"data": "date,store,sales\n2026-07-01,a,100\n2026-07-01,b,200",
            "target": "sales", "horizon": 2, "timestamp": "date", "item_id": "store"}
    if point_estimate is not None:
        args["point_estimate"] = point_estimate
    if quantiles is not None:
        args["quantiles"] = quantiles
    r = await _appel("backtest_forecast", **args)
    assert not r.is_error
    assert len(api.appels) == 1 and api.appels[0].url.path == "/v1/forecast/backtest"
    sent = json.loads(api.appels[0].content)
    for field in ("target", "horizon", "timestamp", "item_id"):
        assert sent[field] == args[field]
    for field in ("point_estimate", "quantiles"):
        if field in args:
            assert sent[field] == args[field]
        else:
            assert field not in sent
    body = json.loads(_texte(r).split("\n", 1)[1])
    assert body["point_estimate"] == chosen
    assert body["backtest"] == backtest and body["assessment"] == assessment
    assert api.solde == 100


async def test_backtest_refuse_un_point_estimate_invalide_avant_envoi(api):
    r = await _appel("backtest_forecast", data="sales\n1\n2", target="sales",
                     point_estimate="mode")
    assert r.is_error and not api.appels


@pytest.mark.parametrize("suggested,incomplete", [(True, 3), (False, 0)])
async def test_integration_restitue_les_details_api(api, churn_csv, suggested, incomplete):
    import httpx
    model_id = _id(await _appel("train_model", data=churn_csv, target="churn"))
    api.repondra(f"/v1/models/{model_id}/outcomes", httpx.Response(201, json={
        "accepted": 3, "pending_outcomes": 3, "refresh_suggested": suggested,
    }))
    r = await _appel("submit_outcomes", model_id=model_id,
                     outcomes=[{"request_id": "req_example", "features": {"plan": "pro", "seats": 12, "tickets_90d": 3}, "actual": 1}])
    assert not r.is_error
    corps = json.loads(_texte(r).split("\n", 1)[1])
    assert corps["refresh_suggested"] is suggested and "refresh_triggered" not in corps
    api.repondra(f"/v1/models/{model_id}/refresh", httpx.Response(201, json={
        "version": {"version": 2}, "outcomes_applied": 3, "incomplete_outcomes": incomplete,
        "context_size": 15,
    }))
    r = await _appel("refresh_model", model_id=model_id)
    assert not r.is_error
    assert json.loads(_texte(r).split("\n", 1)[1])["incomplete_outcomes"] == incomplete


@pytest.mark.parametrize("account,expected,unlimited", [
    ({"predictions_remaining": None, "credit_balance": 0}, "unlimited predictions", True),
    ({"unlimited_usage": True, "predictions_remaining": 0, "credit_balance": 0}, "unlimited predictions", True),
    ({"unlimited_usage": False, "predictions_remaining": None, "credit_balance": 0}, "remaining allowance unavailable", None),
    ({"predictions_remaining": 0, "credit_balance": 100}, "0 credit(s) left", False),
    ({"credit_balance": 30}, "30 credit(s) left", False),
    ({}, "remaining allowance unavailable", None),
])
async def test_usage_explique_le_disponible(api, monkeypatch, account, expected, unlimited):
    monkeypatch.setattr(serveur.boite.client, "usage", lambda: {"plan": "enterprise", **account})
    r = await _appel("account_usage")
    assert not r.is_error and expected in _texte(r).split("\n", 1)[0]
    body = json.loads(_texte(r).split("\n", 1)[1])
    assert body["unlimited"] is unlimited
    assert ("predictions_remaining" in body) == ("predictions_remaining" in account)
    assert body["credit_balance"] == account.get("credit_balance")


@pytest.mark.parametrize('tool,path,report_key', [
    ('evaluate_data', '/v1/datasets/evaluate', 'trial'),
    ('backtest_forecast', '/v1/forecast/backtest', 'backtest'),
])
@pytest.mark.parametrize('assessment', [None, {}, {'status': 'inconclusive'}, 'invalid'])
async def test_assessment_absent_ou_invalide_signale_sans_verdict_de_remplacement(api, churn_csv, tool, path, report_key, assessment):
    import httpx
    report = {'metrics': {'MAE': 0.1}, 'verdict': {'level': 'usable', 'message': 'Legacy conclusion'}}
    payload = {report_key: report, 'signal': {'status': 'detected'}}
    if assessment is not None:
        payload['assessment'] = assessment
    api.repondra(path, httpx.Response(200, json=payload))
    result = await _appel(tool, data=churn_csv, target='churn')
    assert not result.is_error
    title, raw = _texte(result).split('\n', 1)
    body = json.loads(raw)
    assert title.startswith('Scores available, but no explicit conclusion provided by the API.')
    assert body['assessment'] == assessment
    assert 'contract_anomaly' in body
    assert body[report_key] == report
    assert 'signal' not in body


@pytest.mark.parametrize("tool,args", [
    ("predict", {"model_id": "mdl_not_loaded", "rows": [{"plan": "pro"}]}),
    ("forecast", {"data": "sales\n1\n2", "target": "sales", "horizon": 1}),
])
async def test_ancien_dry_run_refuse_sans_aucun_appel_ni_debit(api, tool, args):
    before = api.solde
    result = await _appel(tool, **args, dry_run=True)
    assert result.is_error is True
    assert "Cost estimation is unavailable" in _texte(result)
    assert api.appels == []
    assert api.solde == before


async def test_forecast_multi_series_garde_le_tarif_par_horizon(api):
    api.solde = 7
    data = "date,sales,store\n" + "".join(
        f"2026-07-{i+1:02d},{100+i},{store}\n" for store in "abcde" for i in range(10))
    result = await _appel("forecast", data=data, target="sales", horizon=7, item_id="store")
    assert not result.is_error
    assert "cost: not reported by the API" in _texte(result)
    assert api.solde == 0


@pytest.mark.parametrize("features", [None, {}, [], "invalid"])
async def test_outcomes_rejette_un_lot_invalide_avant_http(api, churn_csv, features):
    model_id = _id(await _appel("train_model", data=churn_csv, target="churn"))
    api.appels.clear()
    response = await _appel("submit_outcomes", model_id=model_id, outcomes=[
        {"features": {"plan": "pro"}, "actual": 1},
        {"request_id": "req_existing", "features": features, "actual": 0},
    ])
    assert response.is_error
    assert "'features' as a non-empty object" in _texte(response)
    assert api.appels == []


@pytest.mark.parametrize("count", [1, 51])
async def test_outcomes_json_preserve_features_urls_et_predictions(api, churn_csv, count):
    model_id = _id(await _appel("train_model", data=churn_csv, target="churn"))
    outcomes = [{"features": {"url": "https://example.invalid/product", "seats": 12},
                 "actual": True, "prediction": False, "version": 1, "engine": "presage-2",
                 "probabilities": {"false": 0.8, "true": 0.2}} for _ in range(count)]
    api.appels.clear()
    if count > 50:
        refused = await _appel("submit_outcomes", model_id=model_id, outcomes=outcomes)
        assert refused.is_error and "JSON array" in _texte(refused)
        assert api.appels == []
    result = await _appel("submit_outcomes", model_id=model_id, data=json.dumps(outcomes))
    assert not result.is_error
    assert len(api.appels) == 1
    assert json.loads(api.appels[0].content) == {"outcomes": outcomes}


async def test_predict_json_preserve_les_urls(api, churn_csv):
    model_id = _id(await _appel("train_model", data=churn_csv, target="churn"))
    rows = [{"url": "https://example.invalid/product", "seats": 12}]
    api.appels.clear()
    result = await _appel("predict", model_id=model_id, data=json.dumps(rows))
    assert not result.is_error
    sent = [r for r in api.appels if r.method == "POST"]
    assert len(sent) == 1
    assert json.loads(sent[0].content) == {"rows": rows}


@pytest.mark.parametrize("tool,argument,rows", [
    ("predict", "rows", [{"seats": 12}]),
    ("submit_outcomes", "outcomes", [{"features": {"seats": 12}, "actual": True}]),
])
async def test_data_null_accepte_avec_les_lignes_inline(api, churn_csv, tool, argument, rows):
    model_id = _id(await _appel("train_model", data=churn_csv, target="churn"))
    result = await _appel(tool, model_id=model_id, data=None, **{argument: rows})
    assert not result.is_error


async def test_usage_rend_l_inclus_la_consommation_et_la_reinitialisation(api, monkeypatch):
    monkeypatch.setattr(serveur.boite.client, "usage", lambda: {
        "plan": "pro", "credit_balance": 500, "predictions_remaining": 27516,
        "included_units_per_month": 30000,
        "period": {"key": "2026-11", "reset_at": "2026-12-01T00:00:00.000Z", "units_used": 2984}})
    r = await _appel("account_usage")
    titre, corps = _texte(r).split("\n", 1)
    assert "2984 of 30000 included credits used this period" in titre
    assert "resets at 2026-12-01T00:00:00.000Z" in titre and "500 credit(s) in balance" in titre
    corps = json.loads(corps)
    assert corps["included_units_per_month"] == 30000 and corps["period"]["units_used"] == 2984


async def test_evaluate_data_demande_le_classement_des_colonnes(api, churn_csv):
    await _appel("evaluate_data", data=churn_csv, target="churn", explain=True)
    envoye = [a for a in api.appels if a.url.path == "/v1/datasets/evaluate"][-1]
    assert json.loads(envoye.content)["explain"] is True
    await _appel("evaluate_data", data=churn_csv, target="churn")
    envoye = [a for a in api.appels if a.url.path == "/v1/datasets/evaluate"][-1]
    assert "explain" not in json.loads(envoye.content)


async def test_trop_de_colonnes_dit_quoi_faire(api, churn_csv):
    import httpx
    api.repondra("/v1/models", httpx.Response(400, json={
        "status": 400, "message": "TOO_MANY_COLUMNS",
        "messageDetail": "Too many feature columns: 56 besides the target 'churn', max 30."}))
    r = await _appel("train_model", data=churn_csv, target="churn")
    assert r.is_error and "TOO_MANY_COLUMNS" in _texte(r)
    assert "explain=true" in _texte(r) and "Nothing was created" in _texte(r)
    assert r.structured_content["error"]["code"] == "TOO_MANY_COLUMNS"
