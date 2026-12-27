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

/** Un trade ouvert au marché à la première alerte et fermé à l'horizon, en fraction du montant. */
export interface NetResult {
  /** Meilleur des deux sens, choisi après coup : 1 acheter, −1 vendre. */
  side: 1 | -1;
  price: number;
  /** Positif : encaissé. */
  funding: number;
  fees: number;
  slip: number;
  mean: number;
  median: number;
  ci: [number, number] | null;
  win: number;
  n: number;
  days: number;
  /** Part des épisodes dont le glissement a été relevé au moment de l'alerte. */
  live: number;
}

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
  /** Centiles 5, 25, 75 et 95 des épisodes, sur la même base que le verdict. */
  spread?: [number, number, number, number];
  /** Absent tant que le funding d'au moins 90 % des épisodes n'est pas relevé. */
  net?: NetResult;
  /** Part des épisodes dont le funding est déjà relevé, tant que `net` manque. */
  net_cover?: number;
  /** [mois « 2026-11 », épisodes, écart moyen]. */
  months?: [string, number, number][];
}

/** Seuils de déclenchement en vigueur côté serveur. */
export interface AlertRule {
  warn: number;
  crit: number;
  window_min?: number;
  baseline_min?: number;
  min_criteria?: number;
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
  rules?: Record<string, AlertRule>;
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

const plain = (x: number, digits = 0) => `${(x * 100).toFixed(digits).replace(".", ",")} %`;

/** Ce qui déclenche ce signal, en clair. null si le serveur n'a pas publié ses seuils. */
export function triggerText(criterion: string, sign: number, rules: Record<string, AlertRule> | undefined): string | null {
  const r = rules?.[criterion];
  if (!r) return null;
  const up = sign > 0;
  switch (criterion) {
    case "price_change":
      return `Le prix ${up ? "monte" : "baisse"} d'au moins ${plain(r.warn)} en ${r.window_min} min. Critique à partir de ${plain(r.crit)}.`;
    case "open_interest":
      return `L'open interest ${up ? "augmente" : "diminue"} d'au moins ${plain(r.warn)} en ${r.window_min} min : des positions ${up ? "s'ouvrent" : "se ferment"} en masse. Critique à partir de ${plain(r.crit)}.`;
    case "volume":
      return `Le rythme des échanges sur ${r.window_min} min atteint ${r.warn} fois celui des ${r.baseline_min} dernières minutes. Critique à partir de ${r.crit} fois.`;
    case "funding_rate":
      return `Le funding ${up ? "dépasse +" : "passe sous −"}${plain(r.warn, 2)} par heure : les ${up ? "acheteurs (longs)" : "vendeurs (shorts)"} paient cher pour garder leur position. Critique à partir de ${plain(r.crit, 2)}.`;
    case "confluence":
      return `Au moins ${r.min_criteria} critères sur 4 (prix, open interest, volume, funding) s'activent ensemble, et le croisement du prix et de l'open interest donne un régime ${up ? "haussier" : "baissier"} avec un score d'au moins ${r.warn} sur 10. Critique à partir de ${r.crit}.`;
    default:
      return null;
  }
}

/** Écart retenu pour le verdict : face aux autres marchés s'il existe, sinon face à la référence. */
export function basis(h: HorizonStats): { mean: number; ci: [number, number] | null; n: number; days: number; median: number | null; peers: boolean } | null {
  if (h.diff !== undefined && (h.matched_n ?? 0) > 0) {
    return { mean: h.diff, ci: h.diff_ci ?? null, n: h.matched_n!, days: h.matched_days ?? 0, median: h.diff_median ?? null, peers: true };
  }
  if (h.mean_vs_btc == null || !h.n_vs_btc) return null;
  return { mean: h.mean_vs_btc, ci: h.excess_ci ?? null, n: h.n_vs_btc, days: h.n_days ?? 0, median: null, peers: false };
}

/**
 * Reste-t-il un gain une fois tout payé ? Mêmes garde-fous que `verdict`.
 *
 * Le sens étant choisi après coup, une moyenne positive ne prouve rien : seul un
 * intervalle qui exclut zéro compte, et l'épisode médian doit aussi gagner.
 */
export function netVerdict(h: HorizonStats | undefined, coins: number, benchmark: string | null = "BTC"): Verdict {
  const unknown = (text: string): Verdict => ({ tone: "unknown", text, significant: false });
  if (h?.net_cover !== undefined && !h.net) return unknown(`Calcul en cours : funding relevé pour ${Math.floor(h.net_cover * 100)} % des épisodes`);
  const n = h?.net;
  if (!n) return unknown("Pas encore de mesure");
  if (coins < MIN_COINS) return unknown(`Concentré sur ${coins} coin${coins > 1 ? "s" : ""} : non généralisable`);
  if (n.n < MIN_CLUSTERS) return unknown(`Trop peu d'épisodes (${n.n})`);
  if (n.days < MIN_DAYS || !n.ci) return unknown(`Trop peu de jours distincts (${n.days})`);
  const range = `${pct(n.mean)} par trade (entre ${pct(n.ci[0])} et ${pct(n.ci[1])})`;
  const how = `${n.side > 0 ? "acheter" : "vendre"}${benchmark ? `, couvert en ${benchmark}` : ""}`;
  if (n.ci[0] > 0 && n.median > 0) return { tone: "positive", text: `Gain net établi, ${how} : ${range}`, significant: true };
  if (n.ci[1] < 0) return { tone: "negative", text: `Perdant dans les deux sens. Le moins mauvais, ${how} : ${range}`, significant: true };
  return { tone: "neutral", text: `Pas de gain net établi, ${how} : ${range}`, significant: false };
}
