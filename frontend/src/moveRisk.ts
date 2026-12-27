/**
 * Risque de mouvement violent sur BTC et ETH dans les 7 jours
 * (cf. backend/app/move_risk.py).
 *
 * Mesure l'AMPLEUR probable, jamais le sens. Les probabilités sont des
 * fréquences observées depuis 2021, les jours où la volatilité implicite des
 * options (DVOL de Deribit) était proche de l'actuelle.
 */

export interface MoveRiskAsset {
  dvol: number;
  dvol_ts: number;
  /** Part des jours de l'an dernier où le DVOL était plus bas. */
  dvol_pct_1y: number;
  /** Mouvement typique (un écart-type) implicite dans le DVOL. */
  sigma_day: number;
  sigma_week: number;
  /** Au moins une journée à ±5 % dans les 7 jours. */
  p_day: number;
  /** Le prix touche +10 % ou −10 % dans les 7 jours. */
  p_touch: number;
  /** Les mêmes fréquences, tous jours confondus depuis 2021. */
  base_day: number;
  base_touch: number;
  similar_days: number;
  /** Écart de DVOL retenu pour « comparable », en points. */
  bandwidth: number;
  days: number;
  since: number;
  /** DVOL des 30 derniers jours. */
  history: number[];
}

export interface MoveRisk {
  version: number;
  ts: number;
  assets: { BTC?: MoveRiskAsset; ETH?: MoveRiskAsset };
}

export type RiskLevel = "calm" | "normal" | "high" | "very_high";

export const RISK_LEVELS: Record<RiskLevel, { label: string; color: string }> = {
  calm: { label: "Calme", color: "text-sky-400" },
  normal: { label: "Normal", color: "text-gray-200" },
  high: { label: "Élevé", color: "text-orange-400" },
  very_high: { label: "Très élevé", color: "text-red-400" },
};

/**
 * Niveau = probabilité actuelle rapportée à la fréquence habituelle de l'actif :
 * l'ETH fait une journée à ±5 % une semaine sur deux, le BTC une sur trois.
 */
export function riskLevel(p: number, base: number): RiskLevel {
  if (!(base > 0) || !isFinite(p)) return "normal";
  // Arrondi : 0,16 / 0,1 vaut 1,5999… en virgule flottante.
  const ratio = Math.round((p / base) * 1000) / 1000;
  if (ratio < 0.7) return "calm";
  if (ratio < 1.2) return "normal";
  if (ratio < 1.6) return "high";
  return "very_high";
}

/** Au-delà, Deribit ne répond plus : l'estimation affichée est la dernière connue. */
export const STALE_MS = 2 * 3600_000;
export const isStale = (risk: MoveRisk, now: number) => now - risk.ts > STALE_MS;

// Espace insécable : « 8.4 % » ne doit jamais être coupé en fin de ligne.
export const pct0 = (x: number) => `${Math.round(x * 100)}\u00a0%`;
export const pct1 = (x: number) => `${(x * 100).toFixed(1)}\u00a0%`;
