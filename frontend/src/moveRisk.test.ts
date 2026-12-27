import { describe, expect, it } from "vitest";
import { isStale, pct0, pct1, riskLevel, RISK_LEVELS, STALE_MS, type MoveRisk } from "./moveRisk";

describe("niveau de risque", () => {
  it("rapporté à la fréquence habituelle de chaque actif", () => {
    // Mesures réelles du 27 décembre 2026 : BTC 36 % (37,5 % d'habitude), ETH 58 % (58 %).
    expect(riskLevel(0.359, 0.375)).toBe("normal");
    expect(riskLevel(0.577, 0.578)).toBe("normal");
    // 40 % serait élevé pour un actif à 25 %, normal pour un actif à 50 %.
    expect(riskLevel(0.4, 0.25)).toBe("very_high");
    expect(riskLevel(0.4, 0.5)).toBe("normal");
  });

  it("seuils : 0,7×, 1,2× et 1,6× la fréquence habituelle", () => {
    expect(riskLevel(0.069, 0.1)).toBe("calm");
    expect(riskLevel(0.07, 0.1)).toBe("normal");
    expect(riskLevel(0.119, 0.1)).toBe("normal");
    expect(riskLevel(0.12, 0.1)).toBe("high");
    expect(riskLevel(0.16, 0.1)).toBe("very_high");
  });

  it("donnée absurde : pas d'alarme inventée", () => {
    expect(riskLevel(0.5, 0)).toBe("normal");
    expect(riskLevel(NaN, 0.3)).toBe("normal");
  });

  it("chaque niveau a un libellé", () => {
    expect(Object.values(RISK_LEVELS).map((l) => l.label)).toEqual(["Calme", "Normal", "Élevé", "Très élevé"]);
  });
});

describe("affichage", () => {
  it("pourcentages", () => {
    expect(pct0(0.359)).toBe("36\u00a0%");
    expect(pct1(0.0844)).toBe("8.4\u00a0%");
  });

  it("estimation périmée après 2 h", () => {
    const r: MoveRisk = { version: 1, ts: 1_000_000, assets: {} };
    expect(isStale(r, 1_000_000 + STALE_MS)).toBe(false);
    expect(isStale(r, 1_000_001 + STALE_MS)).toBe(true);
  });
});
