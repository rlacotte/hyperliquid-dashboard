"""Risque de mouvement : issues sur 7 jours, jours comparables, panne de Deribit."""
from __future__ import annotations

import asyncio

import pytest

from app import move_risk as mr

D = mr.DAY_MS


def flat(days: int, price: float = 100.0, start: int = 0) -> dict[int, mr.Candle]:
    return {start + d: (price, price, price) for d in range(days)}


# --- Issues --------------------------------------------------------------------------
def test_une_journee_a_5_pourcent_dans_les_7_jours():
    px = flat(30)
    px[10] = (106.0, 106.0, 100.0)  # +6 % le jour 10, puis retour à 100 (−5,7 %)
    out = mr.outcomes(px, last_day=29)
    assert out[2] == (False, False)  # jour 10 hors de la fenêtre 3..9
    assert out[3][0] is True and out[9][0] is True
    assert out[10][0] is True  # le retour à 100 le jour 11 est aussi une journée violente
    assert out[11][0] is False


def test_prix_touche_a_10_pourcent_en_seance_meme_si_la_cloture_ne_bouge_pas():
    px = flat(30)
    px[12] = (100.0, 100.0, 89.0)  # mèche à −11 %, clôture inchangée
    out = mr.outcomes(px, last_day=29)
    assert out[5] == (False, True)
    assert out[12] == (False, False)  # la mèche est le jour de départ, pas dans les 7 suivants


def test_fenetre_inachevee_ou_trouee_exclue():
    px = flat(30)
    out = mr.outcomes(px, last_day=20)
    assert max(out) == 13  # 13 + 7 = 20, dernier jour complet
    del px[5]
    assert 0 not in mr.outcomes(px, last_day=29)  # le jour 5 manque dans la fenêtre


# --- Jours comparables ---------------------------------------------------------------------
def test_la_fenetre_s_elargit_faute_de_jours_comparables():
    pairs = [(40.0, (False, False))] * 200 + [(62.0, (True, True))] * 20
    near, bw = mr.similar_days(pairs, 61.0)
    assert bw == 5.0 * 1.5**4 and len(near) == 220  # 25,3 points : rejoint enfin les jours à 40 (écart 21)
    near, bw = mr.similar_days(pairs, 40.0)
    assert bw == 5.0 and len(near) == 200


def test_estimation_sur_un_historique_synthetique():
    days = 400
    dvol = {d: (70.0 if d % 2 else 40.0) for d in range(days)}
    px = flat(days)
    for d in range(0, days, 8):  # une journée violente tous les 8 jours
        px[d] = (110.0, 110.0, 110.0)
    r = mr.assess(dvol, px, today=days)
    assert r["dvol"] == 70.0 and r["dvol_pct_1y"] == pytest.approx(0.5, abs=0.01)  # dernier jour impair
    assert r["sigma_week"] == pytest.approx(0.70 * (7 / 365) ** 0.5, abs=1e-4)
    assert 0 < r["p_day"] <= 1 and 0 < r["base_day"] <= 1
    assert r["similar_days"] >= mr.MIN_SIMILAR and r["days"] == days - 7  # jours 0 à 392 : fenêtre terminée la veille du jour 400
    assert len(r["history"]) == mr.HISTORY_DAYS


def test_pas_d_estimation_sans_historique():
    assert mr.assess({}, flat(10), today=10) is None
    assert mr.assess({d: 50.0 for d in range(10)}, flat(10), today=10) is None


# --- Rafraîchissement ---------------------------------------------------------------------
@pytest.fixture
def kv(monkeypatch):
    store: dict = {}
    monkeypatch.setattr(mr.db, "kv_get", lambda k: store.get(k))
    monkeypatch.setattr(mr.db, "kv_set", lambda k, ts, v: store.__setitem__(k, (ts, v)))
    monkeypatch.setattr(mr.db, "try_claim", lambda *a: True)
    return store


def test_une_panne_de_deribit_garde_la_derniere_estimation(kv, monkeypatch):
    kv[mr._KV_KEY] = (1, {"version": mr.VERSION, "ts": 1, "assets": {"ETH": {"p_day": 0.5, "dvol": 70}}})

    async def fetch(http, cur, now_ms):
        if cur == "ETH":
            raise RuntimeError("403 Forbidden")
        return {d: 50.0 for d in range(300)}, flat(300)

    monkeypatch.setattr(mr, "fetch_series", fetch)
    info = asyncio.run(mr.refresh(None, 300 * D))
    assert "403" in info["errors"]["ETH"]
    saved = kv[mr._KV_KEY][1]["assets"]
    assert saved["ETH"]["p_day"] == 0.5 and saved["BTC"]["dvol"] == 50.0


def test_rien_n_est_ecrit_si_tout_echoue(kv, monkeypatch):
    async def fetch(http, cur, now_ms):
        raise RuntimeError("timeout")

    monkeypatch.setattr(mr, "fetch_series", fetch)
    info = asyncio.run(mr.refresh(None, 300 * D))
    assert set(info["errors"]) == {"BTC", "ETH"} and mr._KV_KEY not in kv


def test_pas_de_requete_avant_30_minutes(kv, monkeypatch):
    kv[mr._KV_KEY] = (1000, {"version": mr.VERSION, "ts": 1000, "assets": {}})

    async def boom(*a):
        raise AssertionError("ne doit pas interroger Deribit")

    monkeypatch.setattr(mr, "fetch_series", boom)
    assert asyncio.run(mr.maybe_refresh(None, 1000 + mr.REFRESH_MS - 1)) is None


def test_ancien_format_ignore(kv):
    kv[mr._KV_KEY] = (1, {"version": 0, "assets": {}})
    assert mr.current() is None


def test_pagination_deribit(monkeypatch):
    calls = []

    async def get(http, method, params):
        calls.append((method, params["start_timestamp"]))
        t = params["start_timestamp"]
        if method == "get_volatility_index_data":
            return {"data": [[t, 0, 0, 0, 55.0]]}
        return {"ticks": [t], "close": [100.0], "high": [101.0], "low": [99.0]}

    monkeypatch.setattr(mr, "_get", get)
    now = mr.START_MS + 2000 * D
    dvol, px = asyncio.run(mr.fetch_series(None, "BTC", now))
    starts = sorted({s for _, s in calls})
    assert starts == [mr.START_MS + i * mr.PAGE_DAYS * D for i in range(3)]
    assert len(calls) == 6 and len(dvol) == 3 and px[mr.START_MS // D] == (100.0, 101.0, 99.0)
