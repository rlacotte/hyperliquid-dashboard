/**
 * Détail des indicateurs de la barre du haut : ce que chacun mesure, comment le
 * lire, et où se situe sa valeur dans son propre historique.
 *
 * Les textes décrivent, sans promettre : aucun de ces indicateurs n'a été testé
 * ici comme prévision (contrairement au risque de mouvement, cf. moveRisk.ts).
 */
import { fmtUsdLarge } from "./format";
import type { AssetMarket, BreadthHistory, CoinHistory, GlobalMetrics, HistoryPoint } from "./types";

export type IndicatorKey = "fear_greed" | "marketcap" | "dominance" | "open_interest" | "volume" | "funding" | "breadth";

export interface Indicator {
  title: string;
  /** Nom de la série dans /api/global-metrics/history. */
  metric: string;
  /** Facteur entre la valeur stockée et la valeur affichée. */
  scale: number;
  format: (v: number) => string;
  /** Échelle fixe du graphique, à l'échelle d'affichage. */
  range?: { min: number; max: number };
  /** Variation relative (montants) ou en points (parts, scores, taux). */
  change: "relative" | "points";
  /** Valeur actuelle, déjà à l'échelle d'affichage. */
  current: (d: GlobalMetrics) => number | null;
  /** Variation 24 h déjà affichée sur la tuile : le panneau reprend la même. */
  change24h?: (d: GlobalMetrics) => number | null;
  measures: string;
  reading: string;
  source: string;
}

const pct1 = (v: number) => `${v.toFixed(1)}\u00a0%`;
/** Taux horaire → % par an, et passage d'une fraction à un pourcentage. */
const FUNDING_SCALE = 24 * 365 * 100;

export const INDICATORS: Record<IndicatorKey, Indicator> = {
  fear_greed: {
    title: "Fear & Greed",
    metric: "fear_greed",
    scale: 1,
    format: (v) => v.toFixed(0),
    change: "points",
    current: (d) => d.fear_greed?.value ?? null,
    measures: "Le sentiment du marché crypto, de 0 (peur extrême) à 100 (avidité extrême).",
    reading:
      "Sous 25, peur extrême ; au-dessus de 75, avidité extrême. Ces zones peuvent durer des semaines : l'indice décrit l'ambiance, il ne dit pas quand elle tourne.",
    source: "alternative.me, une valeur par jour.",
  },
  marketcap: {
    title: "Capitalisation totale",
    metric: "total_marketcap_usd",
    scale: 1,
    format: fmtUsdLarge,
    change: "relative",
    current: (d) => d.coingecko?.total_marketcap_usd ?? null,
    change24h: (d) => (d.coingecko?.marketcap_change_24h_pct == null ? null : d.coingecko.marketcap_change_24h_pct / 100),
    measures: "La valeur de toutes les cryptos réunies : prix de chaque jeton multiplié par le nombre de jetons en circulation.",
    reading:
      "Monte avec les prix, mais aussi quand de nouveaux jetons sont émis, stablecoins compris. Une hausse n'est donc pas toujours de l'argent qui entre.",
    source: "CoinGecko.",
  },
  dominance: {
    title: "Dominance du BTC",
    metric: "btc_dominance",
    scale: 1,
    format: pct1,
    change: "points",
    current: (d) => d.coingecko?.btc_dominance ?? null,
    measures: "La part du BTC dans la valeur totale des cryptos.",
    reading:
      "Monte quand le BTC fait mieux que le reste, que le marché soit en hausse ou en baisse. Recule quand les autres cryptos prennent le relais. Les stablecoins comptent dans le reste.",
    source: "CoinGecko.",
  },
  open_interest: {
    title: "Open interest total",
    metric: "hl_open_interest_usd",
    scale: 1,
    format: fmtUsdLarge,
    change: "relative",
    current: (d) => d.hl_open_interest_usd,
    measures: "La valeur de toutes les positions encore ouvertes sur les cryptos d'Hyperliquid.",
    reading:
      "En hausse, des positions s'ouvrent ; en baisse, elles se ferment. Il ne donne pas de sens : chaque acheteur a un vendeur en face. Exprimé en dollars, il bouge aussi avec les prix.",
    source: "Hyperliquid, chaque minute.",
  },
  volume: {
    title: "Volume sur 24 h",
    metric: "hl_volume_24h_usd",
    scale: 1,
    format: fmtUsdLarge,
    change: "relative",
    current: (d) => d.hl_volume_24h_usd,
    measures: "Le montant échangé sur les cryptos d'Hyperliquid pendant les 24 dernières heures.",
    reading: "Souvent plus faible le week-end et les jours fériés : mieux vaut comparer à la même période de la semaine qu'à la veille.",
    source: "Hyperliquid, chaque minute.",
  },
  funding: {
    title: "Funding moyen",
    metric: "hl_avg_funding",
    scale: FUNDING_SCALE,
    format: (v) => `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(1)}\u00a0%/an`,
    change: "points",
    current: (d) => d.hl_avg_funding * FUNDING_SCALE,
    measures:
      "Ce que les acheteurs (longs) versent aux vendeurs (shorts) chaque heure, ramené à l'année. Moyenne pondérée par l'open interest de chaque crypto.",
    reading:
      "Le taux par défaut d'Hyperliquid est d'environ +11 % par an. Nettement au-dessus, les acheteurs à effet de levier dominent. Sous zéro, ce sont les vendeurs qui paient.",
    source: "Hyperliquid, chaque minute.",
  },
  breadth: {
    title: "Part des cryptos en hausse",
    // Le graphique vient de `breadthSeries` ; cette série moyennée n'est plus affichée.
    metric: "hl_advance_ratio",
    scale: 100,
    format: (v) => `${v.toFixed(0)}\u00a0%`,
    range: { min: 0, max: 100 },
    change: "points",
    current: (d) => {
      const n = d.hl_advance_count + d.hl_decline_count;
      return n > 0 ? (d.hl_advance_count / n) * 100 : null;
    },
    measures: "La part des cryptos d'Hyperliquid dont le prix a monté sur 24 h. Chacune compte autant, quelle que soit sa taille.",
    reading: "Montre si un mouvement est général ou porté par quelques gros coins : un BTC en hausse avec une majorité de cryptos en baisse est un mouvement étroit.",
    source: "Hyperliquid, chaque minute.",
  },
};

const HOUR = 3600_000;

export interface SeriesStats {
  min: number;
  max: number;
  /** Part de l'historique où la valeur était plus basse, de 0 à 1. */
  rank: number;
  /** Étendue réelle de l'historique, en jours. */
  days: number;
  /** null si l'historique ne remonte pas assez loin, ou s'il a un trou à cet endroit. */
  change24h: number | null;
  change7d: number | null;
}

/** `points` et `current` à la même échelle ; points triés par date. */
export function seriesStats(points: HistoryPoint[], current: number, change: Indicator["change"], now: number): SeriesStats | null {
  if (points.length < 2) return null;
  const since = (hours: number): number | null => {
    const target = now - hours * HOUR;
    let best: HistoryPoint | null = null;
    for (const p of points) if (!best || Math.abs(p.t - target) < Math.abs(best.t - target)) best = p;
    // Au plus 10 % d'écart sur la durée (2 h 24 pour 24 h) : un trou de collecte ne s'invente pas.
    if (!best || Math.abs(best.t - target) > hours * HOUR * 0.1) return null;
    if (change === "points") return current - best.v;
    return best.v !== 0 ? current / best.v - 1 : null;
  };
  let min = current;
  let max = current;
  let below = 0;
  for (const p of points) {
    if (p.v < min) min = p.v;
    if (p.v > max) max = p.v;
    if (p.v < current) below++;
  }
  return { min, max, rank: below / points.length, days: (now - points[0].t) / (24 * HOUR), change24h: since(24), change7d: since(168) };
}

export function fmtChange(ind: Indicator, v: number | null): string {
  if (v === null) return "—";
  const sign = v >= 0 ? "+" : "−";
  const a = Math.abs(v);
  if (ind.change === "relative") return `${sign}${(a * 100).toFixed(1)}\u00a0%`;
  return `${sign}${a >= 10 ? a.toFixed(0) : a.toFixed(1)}\u00a0pt${a >= 2 ? "s" : ""}`;
}

// --- Décompositions ------------------------------------------------------------------

/** Cryptos du DEX principal, comme les agrégats de la barre (HIP-3 exclu). */
const cryptos = (assets: AssetMarket[]) => assets.filter((a) => a.coin.indexOf(":") < 0);

export interface Share {
  label: string;
  value: number;
  share: number;
}

/** BTC, ETH et le reste, en dollars et en part. La part de l'ETH n'est relevée que
 *  depuis le 29/12/2026 : avant, il compte avec les autres. */
export function capShares(cg: { total_marketcap_usd: number; btc_dominance: number; eth_dominance: number | null }): Share[] {
  const btc = cg.btc_dominance / 100;
  const eth = cg.eth_dominance === null ? null : cg.eth_dominance / 100;
  const parts: [string, number][] = [["BTC", btc]];
  if (eth !== null) parts.push(["ETH", eth]);
  parts.push([eth === null ? "Autres (ETH et stablecoins compris)" : "Autres (stablecoins compris)", Math.max(0, 1 - btc - (eth ?? 0))]);
  return parts.map(([label, share]) => ({ label, share, value: share * cg.total_marketcap_usd }));
}

// --- Détail par crypto à un moment donné ------------------------------------------------

/** Mesure de /api/global-metrics/by-coin et facteur vers des dollars, ou vers un taux horaire. */
export const COIN_FIELD = { open_interest: "oi", volume: "vol", funding: "funding" } as const;
const COIN_UNIT = { open_interest: 1e3, volume: 1e3, funding: 1e-8 };

export interface CoinValue {
  coin: string;
  value: number;
}

export function liveValues(assets: AssetMarket[], id: keyof typeof COIN_FIELD): CoinValue[] {
  const field = { open_interest: "open_interest_usd", volume: "day_ntl_vlm", funding: "funding" } as const;
  return cryptos(assets).map((a) => ({ coin: a.coin, value: a[field[id]] }));
}

/** Point le plus proche de `t`, à `tolerance` près. */
export function nearest(points: HistoryPoint[], t: number, tolerance: number): HistoryPoint | null {
  let best: HistoryPoint | null = null;
  for (const p of points) if (!best || Math.abs(p.t - t) < Math.abs(best.t - t)) best = p;
  return best && Math.abs(best.t - t) <= tolerance ? best : null;
}

export function coinValues(h: CoinHistory, t: number, tolerance: number, id: keyof typeof COIN_FIELD): CoinValue[] | null {
  const at = nearest(h.points.map((p, i) => ({ t: p[0], v: i })), t, tolerance);
  if (!at) return null;
  const row = h.points[at.v][1];
  return h.coins.flatMap((coin, i) => {
    const v = row[i];
    return v === null ? [] : [{ coin, value: v * COIN_UNIT[id] }];
  });
}

/** Montants triés, avec leur part du total. */
export function valueShares(values: CoinValue[]): Share[] {
  const total = values.reduce((s, v) => s + v.value, 0);
  if (total <= 0) return [];
  return values
    .filter((v) => v.value > 0)
    .sort((a, b) => b.value - a.value)
    .map((v) => ({ label: v.coin, value: v.value, share: v.value / total }));
}

/** Les plus extrêmes d'abord, de chaque côté. */
export function splitFunding(values: CoinValue[]): { longs: CoinValue[]; shorts: CoinValue[] } {
  const x = [...values].sort((a, b) => b.value - a.value);
  return { longs: x.filter((v) => v.value > 0), shorts: x.filter((v) => v.value < 0).reverse() };
}

export function fmtApr(hourly: number): string {
  const v = hourly * FUNDING_SCALE;
  return `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(Math.abs(v) >= 100 ? 0 : 1)}\u00a0%/an`;
}

/** Zones d'alternative.me. */
export function moodLabel(v: number): string {
  const x = Math.round(v);
  if (x <= 24) return "Peur extrême (0 à 24)";
  if (x <= 46) return "Peur (25 à 46)";
  if (x <= 54) return "Neutre (47 à 54)";
  if (x <= 75) return "Avidité (55 à 75)";
  return "Avidité extrême (76 à 100)";
}

/** Écart entre une valeur passée et la valeur actuelle, dans l'unité de `fmtChange`. */
export function sinceThen(ind: Indicator, then: number, now: number): number | null {
  if (ind.change === "points") return now - then;
  return then !== 0 ? now / then - 1 : null;
}

// --- Cryptos en hausse et en baisse, à un moment donné ----------------------------------

export interface Move {
  coin: string;
  /** Variation sur 24 h, en fraction. */
  change: number;
}

export interface Moment {
  /** De la plus forte hausse à la plus faible, et de la plus forte baisse à la plus faible. */
  up: Move[];
  down: Move[];
  /** Part en hausse, en %, comme la tuile : les cryptos inchangées ne comptent pas. */
  share: number | null;
  median: number;
  up5: number;
  down5: number;
}

export const liveMoves = (assets: AssetMarket[]): Move[] => cryptos(assets).map((a) => ({ coin: a.coin, change: a.change_24h_pct }));

/** Variations au point `t` (ms) ; null si le graphique n'a pas ce point. */
export function movesAt(h: BreadthHistory, t: number): Move[] | null {
  const point = h.points.find((p) => p[0] === t);
  if (!point) return null;
  return h.coins.flatMap((coin, i) => {
    const bp = point[1][i];
    return bp === null ? [] : [{ coin, change: bp / 1e4 }];
  });
}

export function moment(moves: Move[]): Moment | null {
  if (moves.length === 0) return null;
  const x = [...moves].sort((a, b) => b.change - a.change);
  const up = x.filter((m) => m.change > 0);
  const down = x.filter((m) => m.change < 0).reverse();
  const mid = Math.floor(x.length / 2);
  return {
    up,
    down,
    share: up.length + down.length > 0 ? (up.length / (up.length + down.length)) * 100 : null,
    median: x.length % 2 ? x[mid].change : (x[mid - 1].change + x[mid].change) / 2,
    up5: up.filter((m) => m.change >= 0.05).length,
    down5: down.filter((m) => m.change <= -0.05).length,
  };
}

/** La courbe, tirée des mêmes relevés que les listes : l'historique ordinaire est
 *  moyenné par tranche et contredirait ce que l'on lit sous le curseur. */
export function breadthSeries(h: BreadthHistory): HistoryPoint[] {
  return h.points.flatMap(([t, changes]) => {
    let up = 0;
    let down = 0;
    for (const c of changes) {
      if (c !== null && c > 0) up++;
      else if (c !== null && c < 0) down++;
    }
    return up + down > 0 ? [{ t, v: up / (up + down) }] : [];
  });
}

export function fmtMoment(t: number): string {
  const d = new Date(t);
  const day = d.toLocaleDateString("fr-FR", { weekday: "short", day: "numeric", month: "short" });
  return `${day} à ${d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" })}`;
}

/** Jours consécutifs, jusqu'à aujourd'hui, passés dans la zone actuelle (peur ou avidité extrême). */
export function extremeStreak(history: number[]): { days: number; zone: "peur" | "avidité"; whole: boolean } | null {
  const last = history[history.length - 1];
  if (last === undefined || (last > 24 && last < 76)) return null;
  const inside = last <= 24 ? (v: number) => v <= 24 : (v: number) => v >= 76;
  let days = 0;
  for (let i = history.length - 1; i >= 0 && inside(history[i]); i--) days++;
  return { days, zone: last <= 24 ? "peur" : "avidité", whole: days === history.length };
}
