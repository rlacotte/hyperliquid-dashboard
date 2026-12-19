import { describe, expect, it } from "vitest";
import { alertSign, findGroup, MIN_CLUSTERS, MIN_DAYS, QUIET_CRITERIA, segmentOf, signalLabel, verdict, type HorizonStats, type TrackRecord } from "./signals";

describe("sens d'une alerte (miroir du backend)", () => {
  it("prix et OI : signe de la variation", () => {
    expect(alertSign({ criterion: "price_change", details: { delta_pct: -0.05 }, direction: null })).toBe(-1);
    expect(alertSign({ criterion: "open_interest", details: { delta_pct: 0.13 }, direction: null })).toBe(1);
  });
  it("funding : signe du taux", () => {
    expect(alertSign({ criterion: "funding_rate", details: { funding: -0.0013 }, direction: null })).toBe(-1);
  });
  it("confluence : direction du régime", () => {
    expect(alertSign({ criterion: "confluence", details: {}, direction: "bearish" })).toBe(-1);
  });
  it("volume : sans sens", () => {
    expect(alertSign({ criterion: "volume", details: { multiple: 4 }, direction: null })).toBe(0);
  });
  it("détail manquant : sans sens plutôt qu'un faux signe", () => {
    expect(alertSign({ criterion: "price_change", details: {}, direction: null })).toBe(0);
  });
});

/** Mesure complète à 24 h ; `over` remplace ce que le test étudie. */
const measured = (over: Partial<HorizonStats> = {}): HorizonStats => ({
  n: 2000, n_vs_btc: 2000, n_clusters: 973, n_days: 72, mean_vs_btc_clusters: -0.0114, p_beat_btc_clusters: 0.41, excess_ci: [-0.0248, 0.0012],
  matched_n: 973, matched_days: 72, diff: -0.0134, diff_median: -0.013, diff_ci: [-0.0229, -0.004], ...over,
});
const noPeers = { matched_n: undefined, matched_days: undefined, diff: undefined, diff_median: undefined, diff_ci: undefined };

describe("verdict", () => {
  it("cas réel : après une hausse brutale, moins bien que les autres cryptos au même moment", () => {
    const v = verdict(measured(), 175);
    expect(v).toMatchObject({ tone: "negative", significant: true });
    expect(v.text).toBe("Moins bien que les autres cryptos : −1.34 % par épisode (entre −2.29 % et −0.40 %)");
  });

  it("un intervalle qui contient zéro n'établit rien, quel que soit le nombre d'alertes", () => {
    const v = verdict(measured({ n: 50_000, diff: 0.0001, diff_median: -0.003, diff_ci: [-0.0047, 0.0049] }), 178);
    expect(v).toMatchObject({ tone: "neutral", significant: false });
    expect(v.text).toContain("Pas d'écart établi avec les autres cryptos");
  });

  it("un écart porté par quelques cas extrêmes n'est pas retenu", () => {
    expect(verdict(measured({ diff: 0.018, diff_median: -0.002, diff_ci: [0.001, 0.035] }), 100).significant).toBe(false);
  });

  it("beaucoup d'alertes d'un seul coin ne donnent aucun verdict", () => {
    expect(verdict(measured(), 1)).toMatchObject({ tone: "unknown", significant: false });
    expect(verdict(measured(), 1).text).toContain("non généralisable");
  });

  it("trop peu d'épisodes, ou concentrés sur trop peu de journées", () => {
    expect(verdict(measured({ matched_n: MIN_CLUSTERS - 1 }), 10).text).toContain("épisodes");
    // Confluence réelle : 22 épisodes mais 16 jours seulement.
    expect(verdict(measured({ matched_n: 22, matched_days: MIN_DAYS - 4 }), 18).text).toBe("Trop peu de jours distincts (16)");
  });

  it("sans témoin (1 h), comparaison au BTC seul, et c'est dit", () => {
    const v = verdict(measured({ ...noPeers, mean_vs_btc_clusters: -0.0034, excess_ci: [-0.0046, -0.0023] }), 173);
    expect(v.tone).toBe("negative");
    expect(v.text).toContain("Moins bien que le BTC");
    expect(v.text).toContain("sans témoin");
  });

  it("HIP-3 : jamais de BTC", () => {
    const up = { diff: 0.0125, diff_median: 0.004, diff_ci: [0.0052, 0.0199] as [number, number] };
    expect(verdict(measured(up), 122, null).text).toContain("Mieux que les autres marchés HIP-3");
    const raw = verdict(measured({ ...noPeers, mean_vs_btc_clusters: 0.003, excess_ci: [0.001, 0.005] }), 122, null);
    expect(raw.text.startsWith("Monte : +0.30 %")).toBe(true);
    expect(raw.text).not.toContain("BTC");
  });

  it("réponse d'un ancien format ou rien à comparer : pas de verdict inventé", () => {
    expect(verdict({ n: 500, n_vs_btc: 500, n_clusters: 174, n_days: 60, mean_vs_btc_clusters: -0.01 }, 55).tone).toBe("unknown");
    expect(verdict({ n: 50, n_vs_btc: 0, p_beat_btc: null, mean_vs_btc: null }, 1).text).toBe("Pas encore de mesure");
  });
});

describe("alertes masquées par défaut", () => {
  it("open interest et volume seulement", () => {
    expect([...QUIET_CRITERIA].sort()).toEqual(["open_interest", "volume"]);
  });
});

describe("libellés", () => {
  it("un libellé lisible par type et sens", () => {
    expect(signalLabel("funding_rate", 1)).toContain("longs paient");
    expect(signalLabel("volume", 0)).toBe("Pic de volume anormal");
  });
});

describe("HIP-3", () => {
  it("segment déduit du préfixe de DEX", () => {
    expect(segmentOf("xyz:TSLA")).toBe("hip3");
    expect(segmentOf("ETH")).toBe("crypto");
  });

  it("une alerte HIP-3 trouve le groupe HIP-3, pas le groupe crypto homonyme", () => {
    const g = (segment: "crypto" | "hip3", alerts: number) => ({ segment, criterion: "funding_rate" as const, sign: 1 as const, alerts, coins: 5, horizons: {} as never });
    const track: TrackRecord = { groups: [g("crypto", 100), g("hip3", 7)], outcomes: 107, horizons_h: [1, 4, 24], lookback_days: 200 };
    expect(findGroup(track, "funding_rate", 1, "hip3")?.alerts).toBe(7);
    expect(findGroup(track, "funding_rate", 1)?.alerts).toBe(100);
  });

  it("une réponse antérieure (sans segment) est traitée comme crypto", () => {
    const track = { groups: [{ criterion: "volume", sign: 0, alerts: 3, coins: 3, horizons: {} }], outcomes: 3, horizons_h: [], lookback_days: 1 } as unknown as TrackRecord;
    expect(findGroup(track, "volume", 0, "crypto")?.alerts).toBe(3);
    expect(findGroup(track, "volume", 0, "hip3")).toBeUndefined();
  });
});
