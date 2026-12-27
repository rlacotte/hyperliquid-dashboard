"""Résultat net : frais, glissement, funding réellement payé."""
from __future__ import annotations

import asyncio

import pytest

from app import alert_engine, poller, trade_costs as tc, track_record as tr
from app.models import TAKER_FEE

from .conftest import make_asset

H = 3600_000
D = 24 * H


# --- Coûts par marché --------------------------------------------------------------------
@pytest.mark.parametrize("coin,meta,fee", [
    ("FET", {}, 0.00045),
    ("xyz:NVDA", {"deployerFeeScale": "1.0", "growthMode": "enabled"}, 0.00009),   # barème officiel : 0,009 %
    ("xyz:XYZ100", {"deployerFeeScale": "0.0", "growthMode": "enabled"}, 0.000045),
    ("io:X", {"deployerFeeScale": "1.0"}, 0.0009),
    ("io:X", {"deployerFeeScale": "0.5"}, 0.000675),
    ("io:X", {}, 0.0009),
])
def test_frais_au_marche_selon_le_bareme(coin, meta, fee):
    assert tc.taker_fee(meta, coin) == pytest.approx(fee)


def test_glissement_aller_retour():
    assert tc.round_trip_impact({"impactPxs": ["99.9", "100.1"]}) == pytest.approx(0.002)
    assert tc.round_trip_impact({"impactPxs": None}) is None and tc.round_trip_impact({}) is None
    assert tc.round_trip_impact({"impactPxs": ["0", "1"]}) is None


def test_les_couts_restent_hors_de_l_api_publique():
    a = poller._build_assets([{"name": "FET"}], [{"markPx": "1", "impactPxs": ["0.99", "1.01"]}], {})[0]
    assert a.impact == pytest.approx(0.02) and a.taker_fee == TAKER_FEE
    assert "impact" not in a.model_dump() and "taker_fee" not in a.model_dump()


def test_cout_habituel_moyenne_puis_glissant(monkeypatch):
    kv = {}
    monkeypatch.setattr(tc.db, "try_claim", lambda *a: True)
    monkeypatch.setattr(tc.db, "kv_get", lambda k: kv.get(k))
    monkeypatch.setattr(tc.db, "kv_set", lambda k, ts, v: kv.__setitem__(k, (ts, v)))
    for x in (0.001, 0.003, None):                       # un relevé sans prix d'impact ne compte pas
        a = make_asset("FET"); a.impact = x
        tc.sample([a], 0)
    assert tc.current()["FET"] == [TAKER_FEE, 0.002, 2]
    tc.sample([make_asset("SOL")], 0)
    assert tc.current()["FET"][1] == 0.002               # marché disparu : dernière valeur gardée


def test_le_glissement_est_note_sur_l_alerte():
    w = alert_engine._CycleWriter({}, 0)
    a, b = make_asset("FET"), make_asset("SOL"); a.impact = 0.00123456789
    for c in ("FET", "SOL"):
        w.create(c, alert_engine.Criterion.PRICE_CHANGE, alert_engine.Severity.WARNING, "m", {"delta_pct": 0.06})
    w.note_impact([a, b])
    details = {i[0]: i[5] for i in w._inserts}
    assert details == {"FET": {"delta_pct": 0.06, "impact": 0.0012346}, "SOL": {"delta_pct": 0.06}}


# --- Funding payé ------------------------------------------------------------------------
def test_funding_des_paiements_qui_suivent_l_alerte():
    rates = {h: 0.001 * h for h in range(10, 40)}
    ts = 10 * H + 5 * 60_000                             # 10 h 05 : le paiement de 10 h est déjà passé
    assert tr.funding_paid(rates, ts, 1) == pytest.approx(0.011)
    assert tr.funding_paid(rates, ts, 4) == pytest.approx(0.011 + 0.012 + 0.013 + 0.014)
    del rates[13]
    assert tr.funding_paid(rates, ts, 4) is None and tr.funding_paid(rates, ts, 1) is not None


def test_plages_regroupees_seulement_si_c_est_moins_cher():
    assert tr.funding_spans([0, 5 * H]) == [(1, 30)]
    assert tr.funding_spans([0, 10 * D]) == [(1, 265)]
    assert tr.funding_spans([40 * D, 0]) == [(1, 25), (961, 985)]


class FundingClient:
    def __init__(self, rates, fail=()):
        self.rates, self.fail, self.calls = rates, fail, []

    async def get_funding_history(self, coin, lo, hi):
        self.calls.append(coin)
        if coin in self.fail:
            raise RuntimeError("429")
        hours = range(-(-lo // H), hi // H + 1)
        return [{"time": h * H + 7, "fundingRate": str(self.rates[coin])} for h in hours][: tr.FUNDING_PAGE]


@pytest.fixture
def funding_db(monkeypatch):
    s = {"kv": {}, "set": [], "rows": []}
    monkeypatch.setattr(tr.db, "outcomes_missing_funding", lambda since, ripe, coins: s["rows"])
    monkeypatch.setattr(tr.db, "set_outcome_funding", s["set"].extend)
    monkeypatch.setattr(tr.db, "kv_get", lambda k: s["kv"].get(k))
    monkeypatch.setattr(tr.db, "kv_set", lambda k, ts, v: s["kv"].__setitem__(k, (ts, v)))
    return s


NOW = 300 * D


def test_funding_net_de_la_couverture_btc_pour_les_cryptos_seulement(funding_db):
    funding_db["rows"] = [{"alert_id": 1, "coin": "FET", "ts": NOW - 40 * H}, {"alert_id": 2, "coin": "xyz:T", "ts": NOW - 40 * H}]
    c = FundingClient({"BTC": 0.0001, "FET": -0.0005, "xyz:T": 0.0002})
    info = asyncio.run(tr.refresh_funding(c, NOW, 10))
    got = {i: (a, b, d) for a, b, d, i in funding_db["set"]}
    assert got[1] == pytest.approx((-0.0006, -0.0024, -0.0144))
    assert got[2] == pytest.approx((0.0002, 0.0008, 0.0048))
    assert info["funding_alerts"] == 2 and c.calls.count("BTC") == 10          # 200 jours : 4 801 h, en 10 pages
    # Passe suivante : seules les heures nouvelles du BTC sont lues.
    asyncio.run(tr.refresh_funding(c, NOW + 2 * H, 10))
    assert c.calls.count("BTC") == 11


def test_budget_de_pages_et_echec_sans_blocage(funding_db):
    funding_db["rows"] = [{"alert_id": i, "coin": c, "ts": t} for i, (c, t) in enumerate(
        [("xyz:A", NOW - 40 * H), ("xyz:B", NOW - 40 * H), ("xyz:C", NOW - 60 * D), ("xyz:C", NOW - 50 * D), ("xyz:C", NOW - 40 * D), ("xyz:C", NOW - 30 * D)])]
    c = FundingClient({"xyz:A": 0.0, "xyz:B": 0.0, "xyz:C": 0.0}, fail=("xyz:B",))
    info = asyncio.run(tr.refresh_funding(c, NOW, 3))
    assert c.calls == ["xyz:A", "xyz:B"] and info["funding_failed"] == ["xyz:B"]    # C demande 2 pages de plus : passe suivante
    assert [r[3] for r in funding_db["set"]] == [0]


# --- Résultat net ----------------------------------------------------------------------------
COSTS = {"BTC": [TAKER_FEE, 0.0001, 9], "FET": [TAKER_FEE, 0.002, 9], "xyz:T": [0.00009, 0.001, 9], "DEAD": [TAKER_FEE, None, 0]}


def alert(coin="FET", day=0, ret=-0.05, btc=0.0, fund=-0.01, slip=None, crit="funding_rate"):
    return {"coin": coin, "ts": day * D, "criterion": crit, "sign": -1, "slip": slip,
            **{f"ret_{h}h": ret for h in tr.HORIZONS_H}, **{f"btc_{h}h": btc for h in tr.HORIZONS_H}, **{f"fund_{h}h": fund for h in tr.HORIZONS_H}}


def net_of(rows):
    return tr.aggregate(rows, None, COSTS)[0]["horizons"]["24h"]


def test_net_d_une_vente_couverte_en_btc():
    n = net_of([alert(ret=-0.05, btc=0.01)])["net"]
    assert n["side"] == -1
    assert n["price"] == pytest.approx(0.06) and n["funding"] == pytest.approx(-0.01)      # shorts payeurs
    assert n["fees"] == pytest.approx(-4 * TAKER_FEE) and n["slip"] == pytest.approx(-0.0021)
    assert n["mean"] == pytest.approx(0.06 - 0.01 - 0.0018 - 0.0021)


def test_net_hip3_sans_couverture_et_glissement_releve_a_l_alerte():
    n = net_of([alert("xyz:T", ret=0.02, fund=-0.003, slip=0.004)])["net"]
    assert (n["side"], n["live"]) == (1, 1.0)
    assert n["mean"] == pytest.approx(0.02 + 0.003 - 0.00018 - 0.004)


def test_le_sens_tient_compte_du_funding():
    """Le prix baisse de 0,5 %, mais vendre coûte 1 % de funding : acheter gagne plus."""
    n = net_of([alert(ret=-0.005, fund=-0.01)])["net"]
    assert n["side"] == 1 and n["price"] == pytest.approx(-0.005) and n["funding"] == pytest.approx(0.01)


def test_pas_de_net_sur_une_couverture_partielle():
    rows = [alert(day=i, fund=0.0 if i < 8 else None) for i in range(10)]
    h = net_of(rows)
    assert "net" not in h and h["net_cover"] == 0.8
    assert "net" not in tr.aggregate(rows)[0]["horizons"]["24h"]                           # coûts inconnus


def test_marche_sans_releve_suppose_peu_liquide():
    costs = {**COSTS, **{f"C{i}": [TAKER_FEE, i / 1000, 9] for i in range(20)}}
    n = tr.aggregate([alert("DEAD")], None, costs)[0]["horizons"]["24h"]["net"]
    assert -n["slip"] > 0.015


def test_un_bruit_sans_tendance_n_est_jamais_gagnant_de_facon_etablie():
    import random

    g = random.Random(4)
    wins = 0
    for _ in range(60):
        rows = [alert(day=d, coin=f"C{k}", ret=g.gauss(0, 0.05), fund=0.0) for d in range(60) for k in range(3)]
        n = tr.aggregate(rows, None, {"BTC": [TAKER_FEE, 0.0, 1]})[0]["horizons"]["24h"]["net"]
        wins += n["ci"][0] > 0
    assert wins <= 6                                                                       # sens choisi après coup compris : 5 % au plus
