"""Track record des alertes : ce qui s'est réellement passé après chacune.

La veille l'a relevé comme le manque principal du marché : les outils vendent des
signaux sans jamais publier ce qu'ils valent. On mesure donc, pour chaque alerte
émise, le rendement du coin à 1 h, 4 h et 24 h.

Trois choix de rigueur :

1. Source : les bougies Hyperliquid (15 min), et non nos propres snapshots.
   Notre collecte a eu ~6 % de couverture jusqu'en novembre 2026 ; les bougies,
   elles, sont complètes côté exchange. Le track record ne dépend donc pas de
   nos trous de collecte.

2. Pas de regard vers le futur : le prix de référence est l'OUVERTURE de la
   première bougie qui commence après l'alerte — le prix auquel on aurait pu
   agir en la recevant. Idem pour chaque horizon.

3. Comparaison au BTC : un jour où tout le marché baisse de 8 %, tous les
   signaux « baissiers » paraissent excellents. Le rendement relatif au BTC
   sur la même fenêtre isole ce que le signal apporte au-delà du marché.

Trois choix revus en décembre 2026, après relecture des données brutes :

4. Le TÉMOIN est la moyenne des autres marchés AU MÊME MOMENT (indice horaire
   équipondéré). L'ancien — les jours ordinaires du même coin — avait deux
   défauts. Il s'était figé : 66 % des alertes crypto dataient d'après le
   7 novembre, contre 9 % de ses jours. Et il était biaisé : écarter les jours
   d'alerte, c'est écarter les jours de forte hausse (ou de chute), donc
   fausser la moyenne du coin. Sur des cours mélangés au hasard, où aucun
   signal ne vaut rien, il annonçait +1,1 % après une hausse.

5. L'INCERTITUDE est calculée par blocs de jours : 60 coins alertés le jour où
   le marché se retourne font une observation, pas 60.

6. Seule la PREMIÈRE alerte du jour compte, pour chaque coin et chaque signal.
   Compter les 85 alertes d'un même coin serait les prendre pour 85
   observations ; en faire la moyenne, comme avant, est un biais : un coin qui
   continue de monter déclenche d'autres alertes, donc ses hausses sont diluées
   et celles qui retombent pèsent plein poids. Sur des cours simulés sans aucun
   signal, la moyenne du jour annonce −0,5 % à 24 h après une hausse et +0,4 %
   après une chute ; la première alerte, 0. C'est aussi la seule connue en
   temps réel : on ne sait jamais, en la recevant, si d'autres suivront.

7. Les DIVISIONS D'ACTIONS (HIP-3) ne sont pas des mouvements. Un regroupement
   de titres (SNXX, cours ×7,7 le 8 décembre 2026) comptait pour +528 % et
   portait à lui seul l'effet « établi » du funding HIP-3. Ces heures sont
   repérées dans les cours, retirées de l'indice, et les alertes voisines ne
   sont pas mesurées (cf. without_splits).

8. Le RÉSULTAT NET suppose un trade ouvert à la première alerte du jour et fermé
   à l'horizon, au marché : écart de prix, moins le funding réellement payé,
   les frais et le glissement. Les cryptos sont couvertes en BTC (quatre ordres,
   donc quatre fois les frais), les marchés HIP-3 ne le sont pas. Le sens
   retenu est le meilleur des deux APRÈS COUP : un résultat positif n'a de
   valeur que si son intervalle exclut zéro (cf. _net).

Coût maîtrisé : une alerte n'est recalculée que lorsqu'un nouvel horizon arrive
à maturité (au plus 3 fois), et chaque passe est bornée en nombre de coins.
"""
from __future__ import annotations

import asyncio
import logging
import math
import statistics
import time
from bisect import bisect_left
from typing import Any

from . import config, db, trade_costs
from .models import TAKER_FEE

logger = logging.getLogger(__name__)

HORIZONS_H = (1, 4, 24)

# Double résolution, imposée par l'API : Hyperliquid ne sert que les 5 000
# dernières bougies. Vérifié en direct : en 15 min, aucune bougie au-delà de
# ~52 jours ; en 1 h, plus de 150 jours d'historique.
# - alertes récentes (< 50 j) : bougies de 15 min, tous les horizons ;
# - alertes plus anciennes : bougies d'1 h, SANS l'horizon 1 h — avec jusqu'à
#   60 min d'écart sur le prix d'entrée, une mesure à 1 h serait fausse.
FINE = {"interval": "15m", "ms": 15 * 60 * 1000, "horizons": HORIZONS_H}
COARSE = {"interval": "1h", "ms": 60 * 60 * 1000, "horizons": (4, 24)}
FINE_MAX_AGE_MS = 50 * 86400_000
CANDLE_MS = FINE["ms"]  # résolution de référence (tests, marges)
TAIL_MS = max(HORIZONS_H) * 3600_000 + COARSE["ms"]
COINS_PER_PASS = 3
PASS_EVERY_SEC = 120
LOOKBACK_DAYS = 200  # bougies d'1 h : ~208 jours disponibles
MARKET = "BTC"

# --- Témoin (indice horaire du marché) et incertitude ---
HOUR_MS = 3600_000
# À 1 h, l'indice horaire est trop grossier : il peut commencer jusqu'à 60 min
# après l'alerte. Le verdict à 1 h se lit donc face à la seule référence.
INDEX_HORIZONS_H = (4, 24)
INDEX_COINS_PER_PASS = 6
INDEX_MIN_COINS = 20
# Une heure ne compte que si presque tous les marchés habituels y sont : les
# plus récentes se remplissent au fil des passes.
INDEX_MIN_SHARE = 0.7
# Un rendement à 24 h déborde sur le lendemain et un mouvement de marché dure
# souvent plus d'un jour.
BLOCK_DAYS = 3
MIN_BLOCKS = 5
# Division ou regroupement d'actions : cours multiplié ou divisé par au moins
# 1,8 d'une heure à l'autre. Une division 2 pour 1 est donc vue, une 3 pour 2 non.
SPLIT_RATIO = 1.8
# Agréger des dizaines de milliers d'alertes à chaque visite coûterait trop de
# CPU : le résumé est recalculé par le cycle et servi depuis kv.
SUMMARY_EVERY_MS = 2 * 3600_000
# 3 : première alerte du jour ; 4 : divisions d'actions écartées ; 5 : dispersion, mois, règles
# 6 : résultat net des coûts
SUMMARY_VERSION = 6
_SUMMARY_KEY = "track_record_summary"
_SUMMARY_CLAIM = "track_record_summary_claim"
# {"cursors": {marché: prochaine heure}, "splits": {marché: [heures]}}
_INDEX_KEY = "market_hours_cursors"

# --- Funding réellement payé ---
FUNDING_PAGE = 500  # paiements horaires par réponse de l'API
FUNDING_EVERY_MS = 10 * 60_000
# Pages par passe : 45 de poids chacune, sur 1 200 par minute.
FUNDING_PAGES_PER_PASS = 6
# Deux fenêtres séparées de moins de 12 jours coûtent moins cher en une requête.
FUNDING_MERGE_H = 288
_FUNDING_CLAIM = "track_record_funding_claim"
_BTC_FUNDING_KEY = "btc_funding"
# Sous cette couverture, le net porterait sur un échantillon biaisé.
NET_MIN_COVER = 0.9


def segment_of(coin: str) -> str:
    """crypto (DEX principal) ou hip3 (actions, indices, matières premières…).

    Référence de comparaison : le BTC pour les cryptos. Pour le HIP-3, aucune
    référence commune ne convient à la fois à TSLA, à l'or et à l'EUR : la
    mesure est en rendement BRUT, et c'est le témoin (les autres marchés HIP-3
    au même moment) qui dit si une alerte change quelque chose.
    """
    return "hip3" if ":" in coin else "crypto"


def _bench(market: list[tuple[int, float]] | None, t_ms: int, cms: int) -> float | None:
    """Prix de la référence ; sans référence (HIP-3), une constante : le
    rendement « relatif » devient alors le rendement brut."""
    return 1.0 if market is None else open_after(market, t_ms, cms)
_PASS_KEY = "track_record_pass"


# --- Calcul pur --------------------------------------------------------------
def signal_sign(criterion: str, details: dict | None, direction: str | None) -> int:
    """Sens de l'alerte : +1 (hausse / positif), −1, ou 0 (sans sens).

    - price_change, open_interest : signe de la variation mesurée ;
    - funding_rate : signe du funding (+ = les longs paient) ;
    - confluence : direction du régime ;
    - volume : un pic de volume n'a pas de sens → 0.
    """
    d = details or {}
    if criterion in ("price_change", "open_interest"):
        v = d.get("delta_pct")
    elif criterion == "funding_rate":
        v = d.get("funding")
    elif criterion == "confluence":
        return {"bullish": 1, "bearish": -1}.get(direction or "", 0)
    else:
        return 0
    try:
        v = float(v)
    except (TypeError, ValueError):
        return 0
    return 1 if v > 0 else -1 if v < 0 else 0


def open_after(candles: list[tuple[int, float]], t_ms: int, candle_ms: int = CANDLE_MS) -> float | None:
    """Ouverture de la première bougie commençant à t_ms ou après.

    `candles` : [(t_ouverture, prix_ouverture)] trié. None si aucune bougie ne
    commence après t_ms (horizon pas encore atteint, ou hors de la plage).
    """
    i = bisect_left(candles, t_ms, key=lambda c: c[0])
    if i >= len(candles):
        return None
    t, px = candles[i]
    # Garde-fou : une bougie très éloignée signale un trou (marché délisté,
    # pause) — mieux vaut pas de mesure qu'une mesure fausse.
    if t - t_ms > 2 * candle_ms:
        return None
    return px if px > 0 else None


def outcome(candles: list[tuple[int, float]], market: list[tuple[int, float]] | None, ts: int, res: dict = FINE) -> dict:
    """Rendements du coin et de la référence aux horizons mesurables à cette
    résolution. `market=None` : pas de référence (HIP-3), rendement brut."""
    cms = res["ms"]
    out: dict[str, Any] = {"px0": None, "resolution_min": cms // 60_000}
    p0 = open_after(candles, ts, cms)
    m0 = _bench(market, ts, cms)
    out["px0"] = p0
    for h in HORIZONS_H:
        if h not in res["horizons"]:
            out[f"ret_{h}h"] = out[f"btc_{h}h"] = None
            continue
        t = ts + h * 3600_000
        ph = open_after(candles, t, cms) if p0 else None
        mh = _bench(market, t, cms) if m0 else None
        out[f"ret_{h}h"] = (ph / p0 - 1) if (p0 and ph) else None
        out[f"btc_{h}h"] = (mh / m0 - 1) if (m0 and mh) else None
    out["complete"] = out[f"ret_{max(HORIZONS_H)}h"] is not None
    return out


DAY_MS = 86400_000


def hourly_returns(candles: list[tuple[int, float]]) -> list[tuple[int, float]]:
    """(heure, rendement d'une ouverture à la suivante). Un trou n'est pas comblé."""
    opens = {t // HOUR_MS: o for t, o in candles if o > 0}
    return [(h, opens[h + 1] / o - 1) for h, o in sorted(opens.items()) if h + 1 in opens]


def find_splits(candles: list[tuple[int, float]]) -> list[int]:
    """Heures (UTC, depuis 1970) où le cours change d'échelle d'une ouverture à
    la suivante : division ou regroupement d'actions."""
    opens = [(t, o) for t, o in candles if o > 0]
    return [
        b[0] // HOUR_MS - 1
        for a, b in zip(opens, opens[1:])
        if b[1] / a[1] >= SPLIT_RATIO or a[1] / b[1] >= SPLIT_RATIO
    ]


def without_splits(rows: list[dict], splits: dict[str, list[int]]) -> list[dict]:
    """Écarte ce qu'une division d'actions fausse.

    - Alerte dans les 24 h qui suivent : le « mouvement » de prix, d'open
      interest ou de volume qui l'a déclenchée est celui de la division. Elle
      disparaît, et ne peut donc pas être la première du jour.
    - Alerte antérieure dont l'horizon enjambe la division : non mesurée.
    """
    if not splits:
        return rows
    out = []
    for r in rows:
        spans = [(k * HOUR_MS, (k + 1) * HOUR_MS) for k in splits.get(r["coin"], ())]
        ts = int(r["ts"])
        if any(a < ts and b > ts - DAY_MS for a, b in spans):
            continue
        for h in HORIZONS_H:
            # +1 h : le prix de sortie est la première ouverture APRÈS l'horizon.
            if any(ts <= a < ts + (h + 1) * HOUR_MS for a, _ in spans):
                r = {**r, f"ret_{h}h": None}
        out.append(r)
    return out


class MarketIndex:
    """Indice horaire équipondéré d'un segment : ce que fait « le marché » sur
    n'importe quelle fenêtre, en temps constant.

    rows : (heure, somme des rendements, nombre de marchés).
    """

    def __init__(self, rows: list[tuple[int, float, int]]) -> None:
        rows = sorted(rows)
        self.first = rows[0][0] if rows else 0
        by = {h: (s, n) for h, s, n in rows}
        size = rows[-1][0] - self.first + 1 if rows else 0
        self.log = [0.0] * (size + 1)
        self.bad = [0] * (size + 1)
        recent: list[int] = []
        for i in range(size):
            s, n = by.get(self.first + i, (0.0, 0))
            # Effectif habituel : le maximum des 7 jours précédents.
            usual = max(recent[-168:], default=0)
            recent.append(n)
            ok = n >= INDEX_MIN_COINS and n >= INDEX_MIN_SHARE * usual
            self.log[i + 1] = self.log[i] + (math.log1p(s / n) if ok else 0.0)
            self.bad[i + 1] = self.bad[i] + (0 if ok else 1)

    def window(self, ts_ms: int, h: int) -> float | None:
        """Rendement de l'indice sur `h` heures, à partir de la première heure
        pleine APRÈS ts_ms : commencer avant compterait comme suite de l'alerte
        le mouvement qui l'a déclenchée."""
        a = -(-ts_ms // HOUR_MS) - self.first
        b = a + h
        if a < 0 or b >= len(self.log) or self.bad[b] != self.bad[a]:
            return None
        return math.expm1(self.log[b] - self.log[a])


def _t975(df: int) -> float:
    """Quantile à 97,5 % de Student (développement de Cornish-Fisher, à 1 % près
    dès 4 degrés de liberté) — évite une dépendance à scipy."""
    z = 1.959964
    return (
        z
        + (z**3 + z) / (4 * df)
        + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * df**2)
        + (3 * z**7 + 19 * z**5 + 17 * z**3 - 15 * z) / (384 * df**3)
    )


def block_interval(points: list[tuple[int, float]]) -> list[float] | None:
    """Intervalle à 95 % de la moyenne de points (jour, valeur), avec une
    erreur-type robuste aux corrélations à l'intérieur d'un bloc de jours."""
    blocks: dict[int, list[float]] = {}
    for day, x in points:
        blocks.setdefault(day // BLOCK_DAYS, []).append(x)
    g = len(blocks)
    if g < MIN_BLOCKS:
        return None
    n = len(points)
    mean = math.fsum(x for _, x in points) / n
    s = math.fsum((math.fsum(v) - len(v) * mean) ** 2 for v in blocks.values())
    half = _t975(g - 1) * math.sqrt(s * g / (g - 1)) / n
    return [round(mean - half, 6), round(mean + half, 6)]


def resolution_for(ts: int, now_ms: int) -> dict:
    return FINE if now_ms - ts < FINE_MAX_AGE_MS else COARSE


def aggregate(rows: list[dict], index: dict[str, MarketIndex] | None = None, costs: dict[str, list] | None = None) -> list[dict]:
    """Statistiques par (critère, sens) et par horizon, sur la première alerte
    du jour de chaque coin (cf. first_alerts).

    Pour chaque groupe : effectif, part des hausses, rendement moyen et médian,
    rendement moyen RELATIF au BTC, et part des cas où le coin a fait mieux que
    le BTC. On n'impose pas de thèse (« un funding positif est baissier ») : on
    montre ce qui s'est passé, à l'interface de le traduire en langage clair.
    """
    groups: dict[tuple[str, int, str], list[dict]] = {}
    for r in rows:
        groups.setdefault((r["criterion"], r["sign"], segment_of(r["coin"])), []).append(r)

    out = []
    for (criterion, sign, segment), items in sorted(groups.items()):
        horizons = {}
        firsts = first_alerts(items)
        price = _pricer(segment, costs) if costs else None
        for h in HORIZONS_H:
            rets = [r[f"ret_{h}h"] for r in firsts if r.get(f"ret_{h}h") is not None]
            if not rets:
                horizons[f"{h}h"] = {"n": 0}
                continue
            # (jour, écart à la référence) : un point par épisode.
            points = [
                (int(r["ts"]) // DAY_MS, r[f"ret_{h}h"] - r[f"btc_{h}h"])
                for r in firsts
                if r.get(f"ret_{h}h") is not None and r.get(f"btc_{h}h") is not None and r["coin"] != MARKET
            ]
            excess = [x for _, x in points]
            horizons[f"{h}h"] = {
                "n": len(rets),
                "p_up": round(sum(1 for x in rets if x > 0) / len(rets), 4),
                "mean": round(statistics.fmean(rets), 6),
                "median": round(statistics.median(rets), 6),
                "n_vs_btc": len(excess),
                "mean_vs_btc": round(statistics.fmean(excess), 6) if excess else None,
                "p_beat_btc": round(sum(1 for x in excess if x > 0) / len(excess), 4) if excess else None,
                "n_days": len({d for d, _ in points}),
                "excess_ci": block_interval(points),
                **_spread(points),
            }
            if index and segment in index and h in INDEX_HORIZONS_H:
                horizons[f"{h}h"].update(_vs_peers(firsts, h, index[segment]))
            if price:
                horizons[f"{h}h"].update(_net(firsts, h, price))
        out.append({
            "criterion": criterion,
            "sign": sign,
            "segment": segment,
            # Ce à quoi se comparent les colonnes « vs » : le BTC, ou rien
            # (rendement brut) pour le HIP-3.
            "benchmark": MARKET if segment == "crypto" else None,
            "alerts": len(items),
            "coins": len({r["coin"] for r in items}),
            "horizons": horizons,
        })
    return out


def first_alerts(items: list[dict]) -> list[dict]:
    """Première alerte de chaque épisode (coin, jour UTC).

    Choisie une fois pour toutes, avant de regarder les résultats : si son
    rendement manque à un horizon, l'épisode n'y est pas mesuré. La remplacer
    par une alerte suivante reviendrait à choisir après coup.
    """
    first: dict[tuple[str, int], dict] = {}
    for r in items:
        key = (r["coin"], int(r["ts"]) // DAY_MS)
        if key not in first or r["ts"] < first[key]["ts"]:
            first[key] = r
    return list(first.values())


def _vs_peers(firsts: list[dict], h: int, index: MarketIndex) -> dict:
    """Écart de chaque épisode à la moyenne des marchés sur la même fenêtre."""
    points = []
    for r in firsts:
        ret = r.get(f"ret_{h}h")
        if ret is None or r["coin"] == MARKET:
            continue
        peers = index.window(int(r["ts"]), h)
        if peers is not None:
            points.append((int(r["ts"]) // DAY_MS, ret - peers))
    if not points:
        return {"matched_n": 0}
    xs = [x for _, x in points]
    return {
        "matched_n": len(points),
        "matched_days": len({d for d, _ in points}),
        "diff": round(statistics.fmean(xs), 6),
        "diff_median": round(statistics.median(xs), 6),
        "diff_ci": block_interval(points),
        # Remplace la dispersion calculée face à la référence : même base que le verdict.
        **_spread(points),
    }


def _pricer(segment: str, costs: dict[str, list]):
    """Frais et glissement d'un aller-retour sur un marché, couverture comprise."""
    known = sorted(v[1] for c, v in costs.items() if v[1] is not None and segment_of(c) == segment)
    # Marché retiré avant tout relevé : il était sans doute peu liquide.
    fallback = known[int(0.9 * (len(known) - 1))] if known else 0.0
    btc = (costs.get(MARKET) or [TAKER_FEE, 0.0, 0])[1] or 0.0

    def price(r: dict) -> tuple[float, float, bool]:
        fee, usual, _n = costs.get(r["coin"]) or (TAKER_FEE, None, 0)
        live = r.get("slip")
        slip = live if live is not None else usual if usual is not None else fallback
        if segment == "crypto":
            return 2 * fee + 2 * TAKER_FEE, slip + btc, live is not None
        return 2 * fee, slip, live is not None

    return price


def _net(firsts: list[dict], h: int, price) -> dict:
    """Ce qu'il reste d'un trade ouvert à la première alerte, dans le meilleur sens.

    Choisir le sens après coup flatte le résultat : c'est un test bilatéral, donc
    à lire avec l'intervalle à 95 %, jamais sur la seule moyenne.
    """
    pts, total, live = [], 0, 0
    for r in firsts:
        ret, ref, fund = r.get(f"ret_{h}h"), r.get(f"btc_{h}h"), r.get(f"fund_{h}h")
        if ret is None or ref is None or r["coin"] == MARKET:
            continue
        total += 1
        if fund is None:
            continue
        fee, slip, at_alert = price(r)
        live += at_alert
        pts.append((int(r["ts"]) // DAY_MS, ret - ref, fund, fee, slip))
    if not total:
        return {}
    if len(pts) < NET_MIN_COVER * total:
        return {"net_cover": round(len(pts) / total, 3)}
    avg = lambda i: statistics.fmean(p[i] for p in pts)  # noqa: E731
    side = 1 if avg(1) - avg(2) >= 0 else -1
    nets = [(d, side * (x - f) - fee - slip) for d, x, f, fee, slip in pts]
    xs = [x for _, x in nets]
    return {
        "net": {
            "side": side,
            "price": round(side * avg(1), 6),
            # Funding positif : l'acheteur paie, le vendeur encaisse.
            "funding": round(-side * avg(2), 6),
            "fees": round(-avg(3), 6),
            "slip": round(-avg(4), 6),
            "mean": round(statistics.fmean(xs), 6),
            "median": round(statistics.median(xs), 6),
            "ci": block_interval(nets),
            "win": round(sum(1 for x in xs if x > 0) / len(xs), 4),
            "n": len(xs),
            "days": len({d for d, _ in nets}),
            "live": round(live / len(xs), 3),
        }
    }


def _spread(points: list[tuple[int, float]]) -> dict:
    """Ce que la moyenne cache : dispersion des épisodes et stabilité dans le temps."""
    xs = sorted(x for _, x in points)
    if not xs:
        return {}
    months: dict[str, list[float]] = {}
    for d, x in points:
        months.setdefault(time.strftime("%Y-%m", time.gmtime(d * 86400)), []).append(x)
    n = len(xs)
    return {
        # Centiles 5, 25, 75 et 95.
        "spread": [round(xs[min(n - 1, int(q * n))], 5) for q in (0.05, 0.25, 0.75, 0.95)],
        "months": [[m, len(v), round(statistics.fmean(v), 5)] for m, v in sorted(months.items())],
    }


def alert_rules() -> dict:
    """Seuils de déclenchement en vigueur, pour que la page n'en recopie aucun."""
    return {
        "price_change": {"warn": config.PRICE_PCT_THRESHOLD_WARN, "crit": config.PRICE_PCT_THRESHOLD_CRIT, "window_min": config.PRICE_LOOKBACK_MIN},
        "open_interest": {"warn": config.OI_PCT_THRESHOLD_WARN, "crit": config.OI_PCT_THRESHOLD_CRIT, "window_min": config.OI_LOOKBACK_MIN},
        "volume": {"warn": config.VOLUME_SPIKE_MULT_WARN, "crit": config.VOLUME_SPIKE_MULT_CRIT, "window_min": config.VOLUME_RECENT_MIN, "baseline_min": config.VOLUME_BASELINE_MIN},
        "funding_rate": {"warn": config.FUNDING_THRESHOLD_WARN, "crit": config.FUNDING_THRESHOLD_CRIT},
        "confluence": {"warn": config.CONFLUENCE_SCORE_WARN, "crit": config.CONFLUENCE_SCORE_CRIT, "min_criteria": config.CONFLUENCE_MIN_CRITERIA},
    }


# --- Orchestration (appelée par le cycle de collecte) ---------------------------
async def maybe_process(client, now_ms: int | None = None) -> dict | None:
    """Au plus toutes les 2 min : résultats d'un petit lot d'alertes, indice du
    marché, et résumé quand il est dû.

    L'indice avance à CHAQUE passe : l'ancien témoin n'avançait que lorsqu'aucune
    alerte n'attendait, ce qui n'arrivait plus, et s'était figé des semaines.
    """
    now_ms = now_ms or int(time.time() * 1000)
    if not db.try_claim(_PASS_KEY, now_ms, PASS_EVERY_SEC * 1000):
        return None
    info = await _process_outcomes(client, now_ms)
    try:
        info.update(await refresh_index(client, now_ms))
        if db.try_claim(_FUNDING_CLAIM, now_ms, FUNDING_EVERY_MS):
            info.update(await refresh_funding(client, now_ms))
        if db.try_claim(_SUMMARY_CLAIM, now_ms, SUMMARY_EVERY_MS):
            store_summary(now_ms)
            info["summary"] = True
    except Exception:
        # Les résultats du lot sont déjà enregistrés : le reste attendra.
        logger.exception("Track record : indice ou résumé en échec")
    return info


async def _process_outcomes(client, now_ms: int) -> dict:
    pending = db.pending_alert_outcomes(now_ms, [h * 3600_000 + COARSE["ms"] for h in HORIZONS_H], LOOKBACK_DAYS)
    if not pending:
        return {"processed": 0}

    by_coin: dict[str, list[dict]] = {}
    for p in pending:
        by_coin.setdefault(p["coin"], []).append(p)
    coins = sorted(by_coin, key=lambda c: min(p["ts"] for p in by_coin[c]))[:COINS_PER_PASS]

    # Une requête de bougies par (coin, résolution) ; le marché une fois par
    # résolution, sur l'union des plages du lot.
    groups: dict[tuple[str, str], list[dict]] = {}
    for coin in coins:
        for p in by_coin[coin]:
            groups.setdefault((coin, resolution_for(p["ts"], now_ms)["interval"]), []).append(p)

    res_by_interval = {FINE["interval"]: FINE, COARSE["interval"]: COARSE}
    ranges: dict[str, tuple[int, int]] = {}
    for (_, interval), items in groups.items():
        cms = res_by_interval[interval]["ms"]
        lo = min(p["ts"] for p in items) - cms
        hi = min(max(p["ts"] for p in items) + TAIL_MS, now_ms)
        cur = ranges.get(interval)
        ranges[interval] = (min(lo, cur[0]), max(hi, cur[1])) if cur else (lo, hi)
    # Le BTC n'est téléchargé que pour les résolutions où le lot contient des
    # cryptos : un lot 100 % HIP-3 n'a pas de référence.
    crypto_intervals = {iv for (coin, iv) in groups if segment_of(coin) == "crypto"}
    market = {iv: await _candles(client, MARKET, iv, *ranges[iv]) for iv in crypto_intervals}

    results = []
    for (coin, interval), items in groups.items():
        res = res_by_interval[interval]
        lo, hi = ranges[interval]
        bench = market[interval] if segment_of(coin) == "crypto" else None
        candles = market[interval] if coin == MARKET else await _candles(client, coin, interval, lo, hi)
        for p in items:
            results.append({**p, **outcome(candles, bench, p["ts"], res)})

    db.upsert_alert_outcomes(results, now_ms)
    logger.info("Track record : %d alertes sur %s", len(results), ",".join(coins))
    return {"processed": len(results), "coins": coins, "pending": len(pending)}


async def refresh_index(client, now_ms: int, batch: int = INDEX_COINS_PER_PASS) -> dict:
    """Ajoute à l'indice les heures manquantes de quelques marchés alertés, les
    moins à jour d'abord. Chaque marché est relu une fois par jour."""
    stored = db.kv_get(_INDEX_KEY)
    state = stored[1] if stored else {"cursors": {}, "splits": {}}
    if "cursors" not in state:
        # Format d'avant les divisions (curseurs seuls) : l'indice HIP-3 en
        # contient peut-être, il est reconstruit. Les cryptos n'en ont pas.
        state = {"cursors": {c: h for c, h in state.items() if segment_of(c) != "hip3"}, "splits": {}}
        db.reset_market_hours("hip3", _INDEX_KEY, now_ms, state)
    # {marché: prochaine heure à ajouter}
    cursors: dict[str, int] = dict(state["cursors"])
    splits: dict[str, list[int]] = dict(state["splits"])
    this_hour = now_ms // HOUR_MS
    floor = this_hour - LOOKBACK_DAYS * 24
    known = {r["coin"]: r["first_ts"] for r in db.alerted_coins(now_ms - LOOKBACK_DAYS * DAY_MS)}
    # Début commun par segment : un indice dont la composition change avec les
    # dates de première alerte ne serait pas comparable dans le temps.
    start = {}
    for coin, ts in known.items():
        seg = segment_of(coin)
        start[seg] = min(start.get(seg, this_hour), max(floor, ts // HOUR_MS))
    due = sorted((c for c in known if this_hour - cursors.get(c, 0) >= 24), key=lambda c: (cursors.get(c, 0), c))
    chosen = due[:batch]
    if not chosen:
        return {}
    results = await asyncio.gather(
        *(_candles(client, c, "1h", max(cursors.get(c, 0), start[segment_of(c)]) * HOUR_MS, now_ms) for c in chosen),
        return_exceptions=True,
    )
    add: dict[tuple[str, int], list[float]] = {}
    failed = []
    for coin, candles in zip(chosen, results):
        if isinstance(candles, BaseException):
            failed.append(coin)
            continue
        since = max(cursors.get(coin, 0), start[segment_of(coin)])
        jumps = [h for h in find_splits(candles) if h >= since] if segment_of(coin) == "hip3" else []
        if jumps:
            logger.info("Division d'actions sur %s : heures %s", coin, jumps)
            splits[coin] = sorted({*splits.get(coin, []), *jumps})
        # L'ouverture de l'heure en cours est connue : l'heure précédente est complète.
        for hour, r in hourly_returns(candles):
            if since <= hour < this_hour and hour not in jumps:
                add.setdefault((segment_of(coin), hour), []).append(r)
        # Marché retiré ou sans bougie : marqué à jour, sinon il bloquerait la file.
        cursors[coin] = this_hour
    db.add_market_hours([(s, h, math.fsum(v), len(v)) for (s, h), v in add.items()], _INDEX_KEY, now_ms, {"cursors": cursors, "splits": splits})
    return {"index_coins": len(chosen) - len(failed), "index_failed": failed, "index_left": len(due) - len(chosen)}


def funding_spans(ts_list: list[int]) -> list[tuple[int, int]]:
    """Plages d'heures [début, fin[ à télécharger pour couvrir 24 h après chaque alerte."""
    spans: list[tuple[int, int]] = []
    for ts in sorted(ts_list):
        lo = ts // HOUR_MS + 1
        hi = lo + max(HORIZONS_H)
        if spans and lo - spans[-1][1] <= FUNDING_MERGE_H:
            spans[-1] = (spans[-1][0], max(hi, spans[-1][1]))
        else:
            spans.append((lo, hi))
    return spans


def funding_paid(rates: dict[int, float], ts: int, h: int) -> float | None:
    """Funding payé par un acheteur pendant les `h` paiements qui suivent `ts`.
    None s'il en manque un : un trou compté pour zéro fausserait les extrêmes."""
    first = ts // HOUR_MS + 1
    hours = [rates.get(k) for k in range(first, first + h)]
    return None if any(x is None for x in hours) else math.fsum(hours)


async def _funding(client, coin: str, lo: int, hi: int) -> dict[int, float]:
    """{heure: taux} sur [lo, hi[, page par page."""
    out: dict[int, float] = {}
    while lo < hi:
        page = await client.get_funding_history(coin, lo * HOUR_MS, hi * HOUR_MS - 1)
        for p in page:
            out[int(p["time"]) // HOUR_MS] = float(p["fundingRate"])
        if len(page) < FUNDING_PAGE:
            break
        lo = max(out) + 1
    return out


async def refresh_funding(client, now_ms: int, pages: int = FUNDING_PAGES_PER_PASS) -> dict:
    """Funding payé après les alertes de quelques marchés, `pages` requêtes au plus."""
    ripe = now_ms - (max(HORIZONS_H) + 1) * HOUR_MS
    since = now_ms - LOOKBACK_DAYS * DAY_MS
    by_coin: dict[str, list[dict]] = {}
    for r in db.outcomes_missing_funding(since, ripe, pages):
        by_coin.setdefault(r["coin"], []).append(r)
    chosen: dict[str, list[tuple[int, int]]] = {}
    used = 0
    for coin, rows in by_coin.items():
        spans = funding_spans([r["ts"] for r in rows])
        cost = sum(math.ceil((b - a) / FUNDING_PAGE) for a, b in spans)
        if chosen and used + cost > pages:
            break
        chosen[coin] = spans
        used += cost
    if not chosen:
        return {}
    btc = await _btc_funding(client, since, now_ms) if any(segment_of(c) == "crypto" for c in chosen) else {}

    async def load(coin: str) -> dict[int, float]:
        if coin == MARKET:
            return btc
        out: dict[int, float] = {}
        for a, b in chosen[coin]:
            out.update(await _funding(client, coin, a, b))
        return out

    loaded = await asyncio.gather(*(load(c) for c in chosen), return_exceptions=True)
    updates, failed = [], []
    for coin, rates in zip(chosen, loaded):
        if isinstance(rates, BaseException):
            failed.append(coin)  # réessayé à la passe suivante, sans compter d'essai
            continue
        hedged = segment_of(coin) == "crypto"
        for r in by_coin[coin]:
            paid = []
            for h in HORIZONS_H:
                own = funding_paid(rates, r["ts"], h)
                ref = funding_paid(btc, r["ts"], h) if hedged else 0.0
                paid.append(None if own is None or ref is None else own - ref)
            updates.append((*paid, r["alert_id"]))
    db.set_outcome_funding(updates)
    return {"funding_coins": len(chosen) - len(failed), "funding_alerts": len(updates), "funding_failed": failed, "funding_pages": used}


async def _btc_funding(client, since_ms: int, now_ms: int) -> dict[int, float]:
    """Funding horaire du BTC, gardé en kv : il sert de couverture à toutes les cryptos."""
    stored = db.kv_get(_BTC_FUNDING_KEY)
    first, rates = (stored[1]["first"], list(stored[1]["rates"])) if stored else (since_ms // HOUR_MS, [])
    end = now_ms // HOUR_MS
    if first + len(rates) < end:
        new = await _funding(client, MARKET, first + len(rates), end + 1)
        for k in range(first + len(rates), end + 1):
            if k > max(new, default=0):
                break
            rates.append(new.get(k))
        keep = max(0, since_ms // HOUR_MS - first)
        first, rates = first + keep, rates[keep:]
        db.kv_set(_BTC_FUNDING_KEY, now_ms, {"first": first, "rates": rates})
    return {first + i: x for i, x in enumerate(rates) if x is not None}


async def _candles(client, coin: str, interval: str, lo: int, hi: int) -> list[tuple[int, float]]:
    raw = await client.get_candles(coin, interval, lo, hi)
    return sorted((int(c["t"]), float(c["o"])) for c in raw if c.get("o") is not None)


def summary() -> dict:
    """Résumé précalculé ; calculé à la volée s'il manque ou date d'un ancien format."""
    stored = db.kv_get(_SUMMARY_KEY)
    if stored and stored[1].get("version") == SUMMARY_VERSION:
        return stored[1]
    return compute_summary(int(time.time() * 1000))


def store_summary(now_ms: int) -> None:
    db.kv_set(_SUMMARY_KEY, now_ms, compute_summary(now_ms))


def compute_summary(now_ms: int) -> dict:
    rows = db.alert_outcomes_rows(LOOKBACK_DAYS)
    stored = db.kv_get(_INDEX_KEY)
    splits = stored[1].get("splits", {}) if stored else {}
    hours: dict[str, list[tuple[int, float, int]]] = {}
    for r in db.market_hours_rows(now_ms // HOUR_MS - LOOKBACK_DAYS * 24):
        hours.setdefault(r["segment"], []).append((r["hour"], r["sum_ret"], r["n"]))
    return {
        "version": SUMMARY_VERSION,
        "ts": now_ms,
        "groups": aggregate(without_splits(rows, splits), {s: MarketIndex(v) for s, v in hours.items()}, trade_costs.current()),
        "outcomes": len(rows),
        # {marché: [horodatages]} : pour pouvoir vérifier ce qui a été écarté.
        "splits": {c: [h * HOUR_MS for h in hs] for c, hs in splits.items()},
        "rules": alert_rules(),
        "horizons_h": list(HORIZONS_H),
        "lookback_days": LOOKBACK_DAYS,
    }
