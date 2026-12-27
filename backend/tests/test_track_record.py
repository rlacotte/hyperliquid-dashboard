"""Track record des alertes : calcul sans regard vers le futur, agrégats, orchestration."""
from __future__ import annotations

import asyncio

import pytest

from app import track_record as tr

M = 60_000
Q = tr.CANDLE_MS  # 15 min
H = 3600_000


def candles(start, n, px_fn):
    """Bougies de 15 min : [(t, ouverture)]."""
    return [(start + i * Q, px_fn(i)) for i in range(n)]


# --- Sens de l'alerte -----------------------------------------------------------
@pytest.mark.parametrize(
    "criterion, details, direction, expected",
    [
        ("price_change", {"delta_pct": -0.05}, None, -1),
        ("price_change", {"delta_pct": 0.08}, None, 1),
        ("open_interest", {"delta_pct": 0.13}, None, 1),
        ("funding_rate", {"funding": -0.0013}, None, -1),
        ("funding_rate", {"funding": 0.002}, None, 1),
        ("confluence", {}, "bullish", 1),
        ("confluence", {}, "bearish", -1),
        ("confluence", {}, "neutral", 0),
        ("volume", {"multiple": 4.2}, None, 0),
        ("price_change", {}, None, 0),
        ("funding_rate", {"funding": "pas un nombre"}, None, 0),
    ],
)
def test_sens(criterion, details, direction, expected):
    assert tr.signal_sign(criterion, details, direction) == expected


# --- Pas de regard vers le futur ----------------------------------------------------
def test_le_prix_de_reference_est_la_bougie_suivant_l_alerte():
    """Alerte à 10:07 : la référence est l'ouverture de 10:15, pas celle de 10:00
    (qui précède l'alerte : on ne pouvait pas y entrer)."""
    c = [(0, 100.0), (Q, 110.0), (2 * Q, 120.0)]
    assert tr.open_after(c, 7 * M) == 110.0


def test_alerte_pile_sur_une_bougie():
    c = [(0, 100.0), (Q, 110.0)]
    assert tr.open_after(c, Q) == 110.0


def test_horizon_pas_encore_atteint():
    c = [(0, 100.0), (Q, 110.0)]
    assert tr.open_after(c, 5 * Q) is None


def test_trou_dans_les_bougies_pas_de_mesure_fausse():
    """Une bougie très éloignée (marché suspendu) ne doit pas servir de prix."""
    c = [(0, 100.0), (10 * Q, 200.0)]
    assert tr.open_after(c, Q) is None


def test_rendements_et_reference_marche():
    # Coin : +1 % par bougie ; marché (BTC) : plat.
    coin = candles(0, 200, lambda i: 100 * (1.01 ** i))
    btc = candles(0, 200, lambda i: 50_000.0)
    o = tr.outcome(coin, btc, ts=1 * M)  # référence = bougie 1
    assert o["px0"] == pytest.approx(101.0)
    # 1 h plus tard : bougie 5 → +4 bougies
    assert o["ret_1h"] == pytest.approx(1.01 ** 4 - 1)
    assert o["btc_1h"] == pytest.approx(0.0)
    assert o["ret_24h"] == pytest.approx(1.01 ** 96 - 1)
    assert o["complete"] is True


def test_resultat_incomplet_si_24h_pas_encore_ecoulees():
    coin = candles(0, 20, lambda i: 100.0)  # 5 h de bougies seulement
    o = tr.outcome(coin, coin, ts=0)
    assert o["ret_1h"] == 0.0
    assert o["ret_4h"] == 0.0
    assert o["ret_24h"] is None
    assert o["complete"] is False


# --- Agrégats ------------------------------------------------------------------------
def row(criterion, sign, r1, b1=0.0, coin="ETH", ts=0, r24=None, b24=None):
    return {"coin": coin, "ts": ts, "criterion": criterion, "sign": sign, "ret_1h": r1, "btc_1h": b1,
            "ret_4h": None, "btc_4h": None, "ret_24h": r24, "btc_24h": b24}


def test_agrege_par_critere_et_sens():
    rows = [row("price_change", 1, 0.02), row("price_change", 1, -0.01, coin="SOL"), row("price_change", -1, -0.03)]
    groups = {(g["criterion"], g["sign"]): g for g in tr.aggregate(rows)}
    up = groups[("price_change", 1)]["horizons"]["1h"]
    assert up["n"] == 2
    assert up["p_up"] == 0.5
    assert up["mean"] == pytest.approx(0.005)
    assert groups[("price_change", -1)]["horizons"]["1h"]["p_up"] == 0.0


def test_le_relatif_au_btc_isole_le_mouvement_de_marche():
    """Tout baisse de 8 % mais le coin seulement de 3 % : en absolu c'est une
    baisse, en relatif il a fait MIEUX que le marché."""
    g = tr.aggregate([row("funding_rate", -1, -0.03, b1=-0.08)])[0]["horizons"]["1h"]
    assert g["mean"] == pytest.approx(-0.03)
    assert g["mean_vs_btc"] == pytest.approx(0.05)
    assert g["p_beat_btc"] == 1.0


def test_le_btc_est_exclu_de_la_comparaison_a_lui_meme():
    g = tr.aggregate([row("volume", 0, 0.01, b1=0.01, coin="BTC")])[0]["horizons"]["1h"]
    assert g["n"] == 1
    assert g["n_vs_btc"] == 0
    assert g["mean_vs_btc"] is None


def test_horizon_sans_donnees():
    g = tr.aggregate([row("volume", 0, 0.01)])[0]["horizons"]["24h"]
    assert g == {"n": 0}


# --- Orchestration --------------------------------------------------------------------
class FakeClient:
    def __init__(self):
        self.calls = []
        self.intervals = []

    async def get_candles(self, coin, interval, lo, hi):
        self.calls.append(coin)
        self.intervals.append((coin, interval))
        step = tr.FINE["ms"] if interval == "15m" else tr.COARSE["ms"]
        n = (hi - lo) // step + 1
        return [{"t": lo + i * step, "o": "100"} for i in range(n)]


def _sans_indice(monkeypatch):
    async def rien(*a):
        return {}

    monkeypatch.setattr(tr, "refresh_index", rien)
    monkeypatch.setattr(tr.db, "try_claim", lambda key, *a: key == tr._PASS_KEY)


def test_lot_borne_et_resultats_enregistres(monkeypatch):
    now = 100 * 86400_000
    pending = [
        {"alert_id": i, "coin": c, "ts": now - 30 * H + i * M, "criterion": "price_change", "severity": "warning", "sign": 1}
        for i, c in enumerate(["AAA", "BBB", "CCC", "DDD", "EEE"])
    ]
    saved = []
    monkeypatch.setattr(tr.db, "try_claim", lambda *a: True)
    monkeypatch.setattr(tr.db, "pending_alert_outcomes", lambda *a: pending)
    monkeypatch.setattr(tr.db, "upsert_alert_outcomes", lambda rows, ts: saved.extend(rows))
    _sans_indice(monkeypatch)
    client = FakeClient()

    info = asyncio.run(tr.maybe_process(client, now))

    # Au plus COINS_PER_PASS coins par passe (+ le marché de référence).
    assert info["processed"] == tr.COINS_PER_PASS
    assert client.calls[0] == tr.MARKET
    assert len(client.calls) == 1 + tr.COINS_PER_PASS
    assert {r["coin"] for r in saved} == {"AAA", "BBB", "CCC"}  # les plus anciens d'abord
    assert all(r["complete"] for r in saved)


def test_passe_recente_ne_refait_rien(monkeypatch):
    monkeypatch.setattr(tr.db, "try_claim", lambda *a: False)

    def boom(*a):
        raise AssertionError("ne doit pas interroger la base")

    monkeypatch.setattr(tr.db, "pending_alert_outcomes", boom)
    assert asyncio.run(tr.maybe_process(FakeClient(), 0)) is None


def test_le_marche_n_est_pas_telecharge_deux_fois(monkeypatch):
    now = 100 * 86400_000
    pending = [{"alert_id": 1, "coin": "BTC", "ts": now - 30 * H, "criterion": "volume", "severity": "warning", "sign": 0}]
    monkeypatch.setattr(tr.db, "try_claim", lambda *a: True)
    monkeypatch.setattr(tr.db, "pending_alert_outcomes", lambda *a: pending)
    monkeypatch.setattr(tr.db, "upsert_alert_outcomes", lambda rows, ts: None)
    _sans_indice(monkeypatch)
    client = FakeClient()
    asyncio.run(tr.maybe_process(client, now))
    assert client.calls == ["BTC"]


# --- Double résolution ------------------------------------------------------------
def test_resolution_selon_l_age():
    now = 300 * 86400_000
    assert tr.resolution_for(now - 10 * 86400_000, now) is tr.FINE
    assert tr.resolution_for(now - 80 * 86400_000, now) is tr.COARSE


def test_resolution_grossiere_ne_produit_pas_d_horizon_1h():
    """À 1 h de résolution, le prix d'entrée peut être décalé de 60 min : une
    mesure à 1 h serait fausse, elle ne doit pas exister."""
    hourly = [(i * H, 100.0 + i) for i in range(60)]
    o = tr.outcome(hourly, hourly, ts=10 * M, res=tr.COARSE)
    assert o["ret_1h"] is None
    assert o["ret_4h"] is not None
    assert o["ret_24h"] is not None
    assert o["resolution_min"] == 60
    assert o["complete"] is True


def test_tolerance_de_trou_suit_la_resolution():
    """Une bougie horaire à 50 min n'est pas un trou en résolution 1 h."""
    hourly = [(0, 100.0), (H, 101.0)]
    assert tr.open_after(hourly, 10 * M, tr.COARSE["ms"]) == 101.0
    assert tr.open_after(hourly, 10 * M, tr.FINE["ms"]) is None


def test_lot_mixte_demande_les_bonnes_resolutions(monkeypatch):
    now = 300 * 86400_000
    pending = [
        {"alert_id": 1, "coin": "OLD", "ts": now - 120 * 86400_000, "criterion": "price_change", "severity": "warning", "sign": 1},
        {"alert_id": 2, "coin": "NEW", "ts": now - 30 * H, "criterion": "price_change", "severity": "warning", "sign": 1},
    ]
    saved = []
    monkeypatch.setattr(tr.db, "try_claim", lambda *a: True)
    monkeypatch.setattr(tr.db, "pending_alert_outcomes", lambda *a: pending)
    monkeypatch.setattr(tr.db, "upsert_alert_outcomes", lambda rows, ts: saved.extend(rows))
    _sans_indice(monkeypatch)
    client = FakeClient()
    asyncio.run(tr.maybe_process(client, now))

    assert ("OLD", "1h") in client.intervals
    assert ("NEW", "15m") in client.intervals
    # Marché de référence téléchargé une fois PAR résolution.
    assert sorted(i for c, i in client.intervals if c == tr.MARKET) == ["15m", "1h"]
    by_id = {r["alert_id"]: r for r in saved}
    assert by_id[1]["ret_1h"] is None and by_id[1]["ret_4h"] is not None
    assert by_id[2]["ret_1h"] is not None


# --- Épisodes : première alerte du jour ------------------------------------------
def test_alertes_d_un_meme_coin_le_meme_jour_forment_un_seul_episode():
    """85 alertes d'un seul coin sur une journée = 1 observation, pas 85."""
    rows = [row("price_change", -1, 0.05, b1=0.0, coin="SOL", ts=i * M) for i in range(85)]
    g = tr.aggregate(rows)[0]
    assert g["alerts"] == 85                      # le nombre d'alertes émises reste affiché
    assert g["horizons"]["1h"]["n"] == g["horizons"]["1h"]["n_vs_btc"] == 1


def test_seule_la_premiere_alerte_du_jour_compte():
    D = 86400_000
    rows = [
        row("volume", 0, 0.90, coin="A", ts=5000),      # suite du premier épisode : ignorée, quel que soit l'ordre reçu
        row("volume", 0, 0.02, coin="A", ts=0),
        row("volume", 0, -0.01, coin="A", ts=D + 5),    # autre jour
        row("volume", 0, -0.03, coin="B", ts=0),        # autre coin
    ]
    h = tr.aggregate(rows)[0]["horizons"]["1h"]
    assert h["n"] == h["n_vs_btc"] == 3 and h["n_days"] == 2
    assert h["mean"] == h["mean_vs_btc"] == pytest.approx((0.02 - 0.01 - 0.03) / 3, abs=1e-6)
    assert h["median"] == -0.01
    assert h["p_up"] == h["p_beat_btc"] == pytest.approx(1 / 3, abs=1e-4)


def test_premiere_alerte_non_mesuree_l_episode_n_est_pas_remplace():
    """Prendre la suivante reviendrait à choisir l'alerte après coup."""
    rows = [row("volume", 0, None, coin="A", ts=0), row("volume", 0, 0.5, coin="A", ts=1000), row("volume", 0, 0.1, coin="B", ts=0)]
    h = tr.aggregate(rows)[0]["horizons"]["1h"]
    assert h["n"] == 1 and h["mean"] == 0.1


def test_un_meme_coin_peut_ouvrir_un_episode_par_signal():
    rows = [row("price_change", 1, 0.02, coin="A", ts=0), row("price_change", -1, -0.02, coin="A", ts=1000)]
    assert [g["horizons"]["1h"]["n"] for g in tr.aggregate(rows)] == [1, 1]


# --- Témoin : indice horaire du marché ---------------------------------------------------
D = 86400_000


def test_rendements_horaires_sans_combler_les_trous():
    candles = [(10 * H, 100.0), (11 * H, 110.0), (13 * H, 99.0), (14 * H, 99.0)]     # heure 12 absente
    assert tr.hourly_returns(candles) == [(10, pytest.approx(0.1)), (13, 0.0)]


def _index(returns, n=30, first=0):
    return tr.MarketIndex([(first + i, r * n, n) for i, r in enumerate(returns)])


def test_indice_compose_les_heures_et_demarre_apres_l_alerte():
    idx = _index([0.10, 0.01, 0.02, 0.0])
    # Alerte à 00:20 : la première heure (+10 %, celle de l'alerte) est exclue.
    assert idx.window(20 * 60_000, 2) == pytest.approx(1.01 * 1.02 - 1)
    assert idx.window(0, 1) == pytest.approx(0.10)                                   # pile à l'heure
    assert idx.window(3 * H, 2) is None                                              # dépasse la fin
    assert tr.MarketIndex([]).window(0, 4) is None


def test_une_heure_incomplete_invalide_la_fenetre():
    rows = [(h, 0.0, 100) for h in range(10)] + [(10, 0.0, 40), (11, 0.0, 100)]       # 40 marchés sur 100
    idx = tr.MarketIndex(rows)
    assert idx.window(5 * H, 4) == 0.0 and idx.window(8 * H, 4) is None
    assert tr.MarketIndex([(h, 0.0, tr.INDEX_MIN_COINS - 1) for h in range(10)]).window(0, 4) is None


def test_ecart_aux_autres_marches_au_meme_moment():
    """Le coin baisse de 5 %, mais tout le marché aussi : l'alerte n'y est pour rien."""
    idx = {"crypto": _index([-0.05] + [0.0] * 60)}
    h24 = tr.aggregate([row("price_change", 1, 0.0, r24=-0.05, b24=-0.01, coin="A", ts=0)], idx)[0]["horizons"]["24h"]
    assert h24["mean_vs_btc"] == pytest.approx(-0.04)                                 # « sous-performe le BTC »…
    assert h24["diff"] == pytest.approx(0.0, abs=1e-6) and h24["matched_n"] == 1      # … comme tout le monde


def test_pas_de_temoin_a_1h_ni_sans_indice():
    r = [row("volume", 0, 0.01, coin="A", ts=0)]
    assert "diff" not in tr.aggregate(r, {"crypto": _index([0.0] * 60)})[0]["horizons"]["1h"]
    assert "diff" not in tr.aggregate(r)[0]["horizons"]["24h"]


def test_le_temoin_ne_fabrique_pas_d_effet():
    """Le défaut corrigé. Cours au hasard, aucun signal possible : écarter les
    jours de hausse du coin annonçait plus de 1 % d'écart ; l'indice, ~0."""
    import random

    g = random.Random(3)
    T, N = 24 * 60, 40
    ret = [[g.gauss(0, 0.015) for _ in range(T)] for _ in range(N)]
    idx = {"crypto": tr.MarketIndex([(t, sum(x[t] for x in ret), N) for t in range(T)])}
    items = []
    for c, x in enumerate(ret):
        for t in range(1, T - 26):
            if x[t - 1] >= 0.04:
                p = 1.0
                for v in x[t:t + 24]:
                    p *= 1 + v
                items.append(row("price_change", 1, 0.0, r24=p - 1, b24=0.0, coin=f"C{c}", ts=t * H))
    h24 = tr.aggregate(items, idx)[0]["horizons"]["24h"]
    assert h24["matched_n"] > 100
    lo, hi = h24["diff_ci"]
    assert lo < 0 < hi and abs(h24["diff"]) < 0.01


# --- Incertitude par blocs de jours --------------------------------------------------
def test_soixante_coins_le_meme_jour_ne_valent_pas_soixante_observations():
    import random

    g = random.Random(1)
    shocks = [g.gauss(0.004, 0.02) for _ in range(12)]
    many = [(b * tr.BLOCK_DAYS, x) for b, x in enumerate(shocks) for _ in range(60)]
    few = [(b * tr.BLOCK_DAYS, x) for b, x in enumerate(shocks)]
    assert tr.block_interval(many) == pytest.approx(tr.block_interval(few), abs=1e-6)
    lo, hi = tr.block_interval(many)
    assert lo < 0 < hi                                   # non significatif, alors que n = 720


def test_intervalle_classique_quand_tout_est_independant():
    import statistics as st

    xs = [0.01, -0.02, 0.03, 0.00, 0.02, -0.01, 0.04, 0.01]
    half = 2.3646 * st.stdev(xs) / len(xs) ** 0.5        # Student, 7 degrés de liberté
    got = tr.block_interval([(i * tr.BLOCK_DAYS, x) for i, x in enumerate(xs)])
    assert got == pytest.approx([st.fmean(xs) - half, st.fmean(xs) + half], abs=2e-5)


def test_trop_peu_de_blocs_pas_d_intervalle():
    assert tr.block_interval([(0, 0.1), (1, 0.2), (3, 0.1), (6, 0.1), (9, 0.1)]) is None


@pytest.mark.parametrize("df, t", [(4, 2.7764), (10, 2.2281), (30, 2.0423)])
def test_quantile_de_student(df, t):
    assert tr._t975(df) == pytest.approx(t, rel=0.01)


# --- L'indice avance même quand des alertes attendent ------------------------------------
def _job(monkeypatch, pending=(), kv=None, coins=(), claims=None):
    state = {"kv": dict(kv or {}), "hours": []}

    def add(rows, key, now, cursors):
        state["hours"].extend(rows)
        state["kv"][key] = (now, dict(cursors))

    monkeypatch.setattr(tr.db, "try_claim", lambda key, *a: True if claims is None else key in claims)
    monkeypatch.setattr(tr.db, "pending_alert_outcomes", lambda *a: list(pending))
    monkeypatch.setattr(tr.db, "upsert_alert_outcomes", lambda rows, ts: None)
    monkeypatch.setattr(tr.db, "alerted_coins", lambda since: [{"coin": c, "first_ts": t} for c, t in coins])
    monkeypatch.setattr(tr.db, "add_market_hours", add)
    monkeypatch.setattr(tr.db, "market_hours_rows", lambda since: [])
    monkeypatch.setattr(tr.db, "alert_outcomes_rows", lambda days: [])
    monkeypatch.setattr(tr.db, "kv_get", lambda k: state["kv"].get(k))
    monkeypatch.setattr(tr.db, "kv_set", lambda k, ts, v: state["kv"].__setitem__(k, (ts, v)))
    return state


NOW = 300 * D + 10 * 60_000


def test_l_indice_avance_meme_avec_des_alertes_en_attente(monkeypatch):
    pending = [{"alert_id": 1, "coin": "AAA", "ts": NOW - 30 * H, "criterion": "volume", "severity": "warning", "sign": 0}]
    s = _job(monkeypatch, pending, coins=[("AAA", NOW - 30 * H), ("BBB", NOW - 50 * H), ("xyz:T", NOW - 10 * H)], claims={tr._PASS_KEY})
    info = asyncio.run(tr.maybe_process(FakeClient(), NOW))
    assert info["processed"] == 1 and info["index_coins"] == 3 and info["index_left"] == 0
    by = {(seg, h): n for seg, h, _, n in s["hours"]}
    # Début commun par segment (AAA relu depuis la première alerte de BBB) ; dernière heure : la précédente.
    assert {n for (seg, _), n in by.items() if seg == "crypto"} == {2}
    assert min(h for seg, h in by if seg == "crypto") == (NOW - 50 * H) // H
    assert max(h for _, h in by) == NOW // H - 1


def test_aucune_heure_comptee_deux_fois(monkeypatch):
    s = _job(monkeypatch, coins=[("AAA", NOW - 50 * H)], claims={tr._PASS_KEY})
    client = FakeClient()
    asyncio.run(tr.maybe_process(client, NOW))
    asyncio.run(tr.maybe_process(client, NOW + 2 * H))            # moins d'un jour après : rien à relire
    assert client.calls == ["AAA"]
    asyncio.run(tr.maybe_process(client, NOW + 25 * H))
    hours = [h for _, h, _, _ in s["hours"]]
    assert len(hours) == len(set(hours)) and max(hours) - min(hours) + 1 == len(hours)


def test_un_marche_en_echec_est_repris_sans_bloquer(monkeypatch):
    s = _job(monkeypatch, coins=[("AAA", NOW - 50 * H), ("BAD", NOW - 50 * H)], claims={tr._PASS_KEY})

    class Flaky(FakeClient):
        async def get_candles(self, coin, *a):
            if coin == "BAD":
                raise RuntimeError("boom")
            return await super().get_candles(coin, *a)

    info = asyncio.run(tr.maybe_process(Flaky(), NOW))
    assert info["index_failed"] == ["BAD"] and "BAD" not in s["kv"][tr._INDEX_KEY][1]["cursors"]
    assert s["kv"][tr._INDEX_KEY][1]["cursors"]["AAA"] == NOW // H


def test_un_indice_en_echec_ne_perd_pas_les_resultats(monkeypatch):
    _job(monkeypatch, claims={tr._PASS_KEY})

    def boom(*a):
        raise RuntimeError("base")

    monkeypatch.setattr(tr.db, "alerted_coins", boom)
    assert asyncio.run(tr.maybe_process(FakeClient(), NOW)) == {"processed": 0}


def test_resume_servi_depuis_le_cache_sauf_ancien_format(monkeypatch):
    s = _job(monkeypatch)
    s["kv"][tr._SUMMARY_KEY] = (0, {"version": tr.SUMMARY_VERSION, "groups": ["cache"]})
    assert tr.summary()["groups"] == ["cache"]
    s["kv"][tr._SUMMARY_KEY] = (0, {"groups": ["ancien"]})
    assert tr.summary()["groups"] == []


# --- Divisions d'actions (HIP-3) ------------------------------------------------------
def test_reperer_une_division_mais_pas_un_mouvement():
    # Cours réels : SNDK 8 pour 1 le 20/11, SNXX regroupé le 08/12.
    assert tr.find_splits([(0, 750.0), (H, 753.69), (2 * H, 92.583), (3 * H, 93.0)]) == [1]
    assert tr.find_splits([(0, 2.0828), (H, 16.049)]) == [0]
    assert tr.find_splits([(0, 100.0), (H, 51.0)]) == [0]                       # 2 pour 1
    assert tr.find_splits([(0, 100.0), (H, 131.0), (2 * H, 90.0)]) == []        # +31 % puis −31 % : vrais mouvements


def test_alertes_faussees_par_une_division():
    k, day = 100, 24 * H                                                         # division pendant l'heure 100
    def alert(ts):
        return {**row("funding_rate", -1, 0.01, coin="xyz:SNXX", ts=ts, r24=5.28, b24=0.0), "ret_4h": 0.02, "btc_4h": 0.0}
    keep = lambda ts: tr.without_splits([alert(ts)], {"xyz:SNXX": [k]})
    # 22 h avant : 1 h et 4 h restent valables, 24 h enjambe la division.
    r = keep((k - 22) * H)[0]
    assert (r["ret_1h"], r["ret_4h"], r["ret_24h"]) == (0.01, 0.02, None)
    assert keep((k - 30) * H)[0]["ret_24h"] == 5.28                              # terminée avant
    assert keep(k * H + 60_000) == [] and keep((k + 20) * H) == []               # déclenchées par la division
    assert keep((k + 1) * H + day)[0]["ret_24h"] == 5.28                         # plus de 24 h après
    assert tr.without_splits([alert(k * H + 60_000)], {"xyz:AUTRE": [k]}) != []


def test_la_division_n_entre_pas_dans_l_indice(monkeypatch):
    s = _job(monkeypatch, coins=[("xyz:SNXX", NOW - 50 * H), ("AAA", NOW - 50 * H)], claims={tr._PASS_KEY})
    jump = NOW // H - 10

    class Split(FakeClient):
        async def get_candles(self, coin, interval, lo, hi):
            return [{"t": h * H, "o": "16" if h > jump else "2"} for h in range(lo // H, hi // H + 1)]

    asyncio.run(tr.maybe_process(Split(), NOW))
    assert s["kv"][tr._INDEX_KEY][1]["splits"] == {"xyz:SNXX": [jump]}           # crypto : jamais une division
    hours = {(seg, h): r for seg, h, r, _ in s["hours"]}
    assert ("hip3", jump) not in hours and hours["hip3", jump - 1] == 0
    assert hours["crypto", jump] == 7.0


def test_ancien_indice_hip3_reconstruit_sans_toucher_aux_cryptos(monkeypatch):
    s = _job(monkeypatch, coins=[("AAA", NOW - 50 * H), ("xyz:T", NOW - 50 * H)], claims={tr._PASS_KEY})
    s["kv"][tr._INDEX_KEY] = (0, {"AAA": NOW // H, "xyz:T": NOW // H})
    reset = []
    monkeypatch.setattr(tr.db, "reset_market_hours", lambda seg, key, now, state: reset.append((seg, state["cursors"])))
    client = FakeClient()
    asyncio.run(tr.maybe_process(client, NOW))
    assert reset == [("hip3", {"AAA": NOW // H})] and client.calls == ["xyz:T"]
    asyncio.run(tr.maybe_process(client, NOW + 2 * H))
    assert len(reset) == 1


# --- Détail d'un signal -----------------------------------------------------------------
def test_dispersion_et_mois_sur_la_meme_base_que_le_verdict():
    idx = {"crypto": _index([0.0] * 24 * 80)}
    rows = [row("volume", 0, 0.001 * i, coin=f"C{i}", ts=i * D, r24=0.01 * i, b24=0.5) for i in range(40)]      # janvier et février 1970
    h = tr.aggregate(rows, idx)[0]["horizons"]
    assert [m[:2] for m in h["24h"]["months"]] == [["1970-01", 31], ["1970-02", 9]]
    assert h["24h"]["months"][0][2] == pytest.approx(0.15)                           # face aux autres marchés, pas au BTC
    assert h["24h"]["spread"] == [0.02, 0.1, 0.3, 0.38]
    assert h["1h"]["spread"][0] == pytest.approx(0.002)                              # sans témoin : face à la référence


def test_les_seuils_publies_sont_ceux_du_moteur(monkeypatch):
    monkeypatch.setattr(tr.config, "PRICE_PCT_THRESHOLD_WARN", 0.07)
    r = tr.alert_rules()
    assert r["price_change"]["warn"] == 0.07 and r["price_change"]["window_min"] == tr.config.PRICE_LOOKBACK_MIN
    assert set(r) == {"price_change", "open_interest", "volume", "funding_rate", "confluence"}
