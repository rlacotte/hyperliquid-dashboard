/**
 * Lecture du track record des alertes (cf. backend/app/track_record.py).
 *
 * Le danger d'un track record est de faire dire aux chiffres plus qu'ils ne
 * disent. Les garde-fous :
 * - l'unité est l'ÉPISODE (coin, jour), mesuré à sa PREMIÈRE alerte : 85 alertes
 *   d'un seul coin ne sont pas 85 observations, et en faire la moyenne serait
 *   biaisé (un coin qui continue de monter en déclenche d'autres) ;
 * - l'incertitude est calculée par blocs de jours : 60 coins alertés le jour où
 *   le marché se retourne ne sont pas 60 observations ;
 * - pas de verdict sous 3 coins, 20 épisodes ou 20 jours distincts ;
 * - à 4 h et 24 h, la comparaison porte sur les AUTRES MARCHÉS AU MÊME MOMENT.
 *   À 1 h, l'indice horaire serait trop grossier : comparaison au BTC seul.
 */
import type { Alert, Criterion } from "./types";

export type HorizonKey = "1h" | "4h" | "24h";

/** Toutes les statistiques portent sur la première alerte du jour de chaque coin. */
export interface HorizonStats {
  /** Épisodes mesurés, BTC compris. */
  n: number;
  p_up?: number;
  mean?: number;
  median?: number;
  /** Épisodes comparés à la référence (hors BTC lui-même). */
  n_vs_btc?: number;
  mean_vs_btc?: number | null;
  p_beat_btc?: number | null;
  /** Jours distincts couverts par ces épisodes. */
  n_days?: number;
  /** Intervalle à 95 % de l'écart moyen à la référence. */
  excess_ci?: [number, number] | null;
  /** Écart moyen aux autres marchés au même moment (4 h et 24 h). */
  matched_n?: number;
  matched_days?: number;
  diff?: number;
  diff_median?: number;
  diff_ci?: [number, number] | null;
}

export type Segment = "crypto" | "hip3";

/** Segment d'un coin : les ids HIP-3 sont préfixés par leur DEX ("xyz:TSLA"). */
export const segmentOf = (coin: string): Segment => (coin.includes(":") ? "hip3" : "crypto");

export interface TrackGroup {
  /** Absent des réponses antérieures au HIP-3 : traité comme crypto. */
  segment?: Segment;
  /** Référence des colonnes « vs » : "BTC", ou null (rendement brut, HIP-3). */
  benchmark?: string | null;
  criterion: Criterion;
  sign: -1 | 0 | 1;
  alerts: number;
  coins: number;
  horizons: Record<HorizonKey, HorizonStats>;
}

export interface TrackRecord {
  groups: TrackGroup[];
  outcomes: number;
  horizons_h: number[];
  lookback_days: number;
  /** Absents des réponses antérieures à décembre 2026. */
  version?: number;
  ts?: number;
  /** Divisions d'actions écartées : {marché: [horodatages]}. */
  splits?: Record<string, number[]>;
}

/** Même règle que le backend (signal_sign) : sens de l'alerte. */
export function alertSign(a: Pick<Alert, "criterion" | "details" | "direction">): -1 | 0 | 1 {
  const d = (a.details ?? {}) as Record<string, unknown>;
  let v: unknown;
  if (a.criterion === "price_change" || a.criterion === "open_interest") v = d.delta_pct;
  else if (a.criterion === "funding_rate") v = d.funding;
  else if (a.criterion === "confluence") return a.direction === "bullish" ? 1 : a.direction === "bearish" ? -1 : 0;
  else return 0;
  const n = typeof v === "number" ? v : parseFloat(String(v));
  if (!Number.isFinite(n) || n === 0) return 0;
  return n > 0 ? 1 : -1;
}

const LABELS: Record<string, string> = {
  "price_change|1": "Hausse brutale du prix",
  "price_change|-1": "Chute brutale du prix",
  "open_interest|1": "Afflux d'open interest",
  "open_interest|-1": "Fuite d'open interest",
  "funding_rate|1": "Funding extrême positif (longs paient)",
  "funding_rate|-1": "Funding extrême négatif (shorts paient)",
  "volume|0": "Pic de volume anormal",
  "confluence|1": "Confluence haussière",
  "confluence|-1": "Confluence baissière",
  "confluence|0": "Confluence neutre",
  "funding_arb|0": "Arbitrage de funding persistant",
};

export const signalLabel = (criterion: string, sign: number): string => LABELS[`${criterion}|${sign}`] ?? `${criterion} (${sign})`;

export function findGroup(track: TrackRecord | null | undefined, criterion: string, sign: number, segment: Segment = "crypto"): TrackGroup | undefined {
  return track?.groups.find((g) => g.criterion === criterion && g.sign === sign && (g.segment ?? "crypto") === segment);
}

/** Épisodes (coin × jour) minimum. */
export const MIN_CLUSTERS = 20;
/** Un signal concentré sur quelques journées de marché n'est pas mesuré. */
export const MIN_DAYS = 20;
/** Un résultat porté par un ou deux coins n'est pas généralisable. */
export const MIN_COINS = 3;

/**
 * Alertes masquées par défaut : environ la moitié du volume, pour un effet nul
 * ou très faible sur la suite du cours. Elles continuent d'être émises et
 * mesurées, et comptent toujours dans la confluence.
 */
export const QUIET_CRITERIA: Criterion[] = ["open_interest", "volume"];

export interface Verdict {
  tone: "positive" | "negative" | "neutral" | "unknown";
  text: string;
  significant: boolean;
}

const pct = (x: number) => `${x >= 0 ? "+" : "−"}${Math.abs(x * 100).toFixed(2)} %`;

/**
 * Le coin a-t-il fait mieux ou moins bien que les autres après ce type d'alerte ?
 *
 * Volontairement sans thèse de trading : on dit ce qui s'est passé, pas ce
 * qu'il faudrait faire.
 *
 * `benchmark` : "BTC" pour les cryptos ; null pour le HIP-3, mesuré en
 * rendement brut (aucune référence commune à des actions, de l'or et des devises).
 */
export function verdict(h: HorizonStats | undefined, coins: number, benchmark: string | null = "BTC"): Verdict {
  const unknown = (text: string): Verdict => ({ tone: "unknown", text, significant: false });
  if (!h || !h.n_vs_btc) return unknown("Pas encore de mesure");
  if (coins < MIN_COINS) return unknown(`Concentré sur ${coins} coin${coins > 1 ? "s" : ""} : non généralisable`);

  const peers = h.diff !== undefined && (h.matched_n ?? 0) > 0;
  const n = peers ? h.matched_n! : h.n_vs_btc;
  const days = (peers ? h.matched_days : h.n_days) ?? 0;
  const mean = peers ? h.diff! : h.mean_vs_btc;
  const ci = peers ? h.diff_ci : h.excess_ci;
  if (n < MIN_CLUSTERS) return unknown(`Trop peu d'épisodes (${n})`);
  if (days < MIN_DAYS) return unknown(`Trop peu de jours distincts (${days})`);
  if (!ci || mean === null || mean === undefined) return unknown("Mesure en cours de recalcul");

  const ref = peers ? (benchmark ? "les autres cryptos" : "les autres marchés HIP-3") : benchmark ? `le ${benchmark}` : null;
  const range = `${pct(mean)} en moyenne (entre ${pct(ci[0])} et ${pct(ci[1])})`;
  const note = peers ? "" : ", sans témoin";
  // L'écart doit exister aussi pour l'épisode médian : sinon il ne tient qu'à quelques cas extrêmes.
  const broad = !peers || h.diff_median === undefined || Math.sign(h.diff_median) === Math.sign(mean);
  const significant = (ci[0] > 0 || ci[1] < 0) && broad;
  if (!significant) return { tone: "neutral", text: `Pas d'écart établi${ref ? ` avec ${ref}` : ""} : ${range}${note}`, significant };
  const better = mean > 0;
  const lead = ref ? `${better ? "Mieux" : "Moins bien"} que ${ref}` : better ? "Monte" : "Baisse";
  return { tone: better ? "positive" : "negative", text: `${lead} : ${range}${note}`, significant };
}
