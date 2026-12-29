import { describe, expect, it } from "vitest";
import {
  breadthSeries, capShares, coinValues, extremeStreak, fmtApr, fmtChange, INDICATORS, liveMoves, liveValues, moment, moodLabel, movesAt, nearest,
  seriesStats, sinceThen, splitFunding, valueShares,
} from "./indicators";
import type { AssetMarket, BreadthHistory, GlobalMetrics, HistoryPoint } from "./types";

const H = 3600_000;
const NOW = 1_000 * 24 * H;
const asset = (coin: string, over: Partial<AssetMarket> = {}): AssetMarket =>
  ({ coin, funding: 0, open_interest_usd: 5e6, day_ntl_vlm: 5e6, change_24h_pct: 0, ...over }) as AssetMarket;
/** Un point toutes les 2 h sur `days` jours, valeur selon l'ancienneté en heures. */
const series = (days: number, f: (hoursAgo: number) => number): HistoryPoint[] =>
  Array.from({ length: days * 12 }, (_, i) => days * 24 - 2 * i).map((ago) => ({ t: NOW - ago * H, v: f(ago) }));

describe("repères d'un indicateur", () => {
  it("variations, étendue et rang", () => {
    const s = seriesStats(series(27, (ago) => 200 - ago / 10), 220, "relative", NOW)!;
    expect(s.change24h).toBeCloseTo(220 / (200 - 2.4) - 1, 6);
    expect(s.change7d).toBeCloseTo(220 / (200 - 16.8) - 1, 6);
    expect(s.max).toBe(220); // la valeur du moment compte dans l'étendue
    expect(s.rank).toBe(1);
    expect(s.days).toBeCloseTo(27, 6);
  });

  it("scores et taux : écart en points, pas en pourcentage", () => {
    const s = seriesStats(series(10, () => 12), 16, "points", NOW)!;
    expect(s.change24h).toBe(4);
    expect(fmtChange(INDICATORS.fear_greed, s.change24h)).toBe("+4.0\u00a0pts");
    expect(fmtChange(INDICATORS.dominance, -0.3)).toBe("−0.3\u00a0pt");
    expect(fmtChange(INDICATORS.marketcap, -0.0195)).toBe("−1.9\u00a0%");
  });

  it("trou de collecte ou historique trop court : pas de variation inventée", () => {
    const gap = series(27, () => 100).filter((p) => Math.abs(NOW - 24 * H - p.t) > 5 * H);
    const s = seriesStats(gap, 110, "relative", NOW)!;
    expect(s.change24h).toBeNull();
    expect(s.change7d).toBeCloseTo(0.1, 6);
    expect(seriesStats(series(3, () => 100), 110, "relative", NOW)!.change7d).toBeNull();
    expect(fmtChange(INDICATORS.volume, null)).toBe("—");
    expect(seriesStats([], 1, "points", NOW)).toBeNull();
  });
});

describe("décompositions", () => {
  const assets = [
    asset("BTC", { open_interest_usd: 60e6, change_24h_pct: 0.02, funding: 1.25e-5 }),
    asset("ETH", { open_interest_usd: 30e6, change_24h_pct: -0.06, funding: -2e-5 }),
    asset("SOL", { open_interest_usd: 10e6, change_24h_pct: 0.07, funding: 9e-5 }),
    asset("xyz:TSLA", { open_interest_usd: 900e6, change_24h_pct: 0.5, funding: 1 }),
    asset("TINY", { open_interest_usd: 10, day_ntl_vlm: 10, change_24h_pct: 3, funding: 1 }),
  ];

  it("parts calculées sur les cryptos seules, comme le total de la barre", () => {
    const top = valueShares(liveValues(assets, "open_interest"));
    expect(top.map((t) => t.label)).toEqual(["BTC", "ETH", "SOL", "TINY"]);
    expect(top[0].share).toBeCloseTo(0.6, 5);
    expect(valueShares([])).toEqual([]);
  });

  it("funding : chaque côté, le plus extrême d'abord", () => {
    const x = splitFunding(liveValues(assets, "funding"));
    expect(x.longs.map((a) => a.coin)).toEqual(["TINY", "SOL", "BTC"]);
    expect(x.shorts.map((a) => a.coin)).toEqual(["ETH"]);
    expect(fmtApr(1.25e-5)).toBe("+11.0\u00a0%/an");
    expect(fmtApr(-2e-4)).toBe("−175\u00a0%/an");
  });

  it("à une date passée : le relevé le plus proche, dans la bonne unité, ou rien", () => {
    const h = { coins: ["BTC", "NEUF"], points: [[1000, [5000, null]], [2000, [6000, 10]]] as [number, (number | null)[]][] };
    expect(coinValues(h, 1300, 500, "open_interest")).toEqual([{ coin: "BTC", value: 5e6 }]);
    expect(coinValues(h, 1900, 500, "volume")).toHaveLength(2);
    expect(coinValues(h, 9000, 500, "volume")).toBeNull();
    expect(coinValues({ coins: [], points: [] }, 0, 1, "volume")).toBeNull();
    expect(nearest([{ t: 5, v: 1 }], 7, 1)).toBeNull();
  });

  it("écart depuis le point choisi", () => {
    expect(sinceThen(INDICATORS.volume, 200, 220)).toBeCloseTo(0.1, 9);
    expect(sinceThen(INDICATORS.fear_greed, 20, 12)).toBe(-8);
    expect([12, 25, 50, 60, 80].map((v) => moodLabel(v).split(" (")[0])).toEqual(["Peur extrême", "Peur", "Neutre", "Avidité", "Avidité extrême"]);
  });

  it("en ce moment : hausses et baisses des cryptos seules, triées par ampleur", () => {
    const m = moment(liveMoves(assets))!;
    expect(m.up.map((x) => x.coin)).toEqual(["TINY", "SOL", "BTC"]);
    expect(m.down.map((x) => x.coin)).toEqual(["ETH"]);
    expect(m).toMatchObject({ up5: 2, down5: 1, share: 75 });
    expect(m.median).toBeCloseTo(0.045, 9);
    expect(moment([])).toBeNull();
  });

  it("répartition de la capitalisation : total de 100 %", () => {
    const s = capShares({ total_marketcap_usd: 2e12, btc_dominance: 55, eth_dominance: 11 });
    expect(s.reduce((a, r) => a + r.share, 0)).toBeCloseTo(1, 9);
    expect(s[0].value).toBeCloseTo(1.1e12, 0);
    const old = capShares({ total_marketcap_usd: 2e12, btc_dominance: 55, eth_dominance: null });
    expect(old.map((r) => r.label)).toEqual(["BTC", "Autres (ETH et stablecoins compris)"]);
    expect(old[1].share).toBeCloseTo(0.45, 9);
  });

  it("jours de suite en zone extrême", () => {
    expect(extremeStreak([40, 20, 12, 16])).toEqual({ days: 3, zone: "peur", whole: false });
    expect(extremeStreak([10, 12])).toEqual({ days: 2, zone: "peur", whole: true });
    expect(extremeStreak([50, 80])).toEqual({ days: 1, zone: "avidité", whole: false });
    expect(extremeStreak([10, 50])).toBeNull();
    expect(extremeStreak([])).toBeNull();
  });
});

describe("définitions", () => {
  it("valeur actuelle à la même échelle que l'historique", () => {
    const d = { hl_avg_funding: 1.25e-5, hl_advance_count: 98, hl_decline_count: 78, coingecko: null, fear_greed: null } as unknown as GlobalMetrics;
    expect(INDICATORS.funding.current(d)).toBeCloseTo(10.95, 6);
    expect(1.25e-5 * INDICATORS.funding.scale).toBeCloseTo(10.95, 6);
    expect(INDICATORS.breadth.current(d)).toBeCloseTo(55.7, 1);
    expect(INDICATORS.marketcap.current(d)).toBeNull();
    expect(INDICATORS.marketcap.change24h!(d)).toBeNull();
    const cg = { coingecko: { marketcap_change_24h_pct: 1.77 } } as unknown as GlobalMetrics;
    expect(fmtChange(INDICATORS.marketcap, INDICATORS.marketcap.change24h!(cg))).toBe("+1.8\u00a0%");
  });
});

describe("cryptos en hausse et en baisse au fil du graphique", () => {
  const h: BreadthHistory = {
    coins: ["BTC", "ETH", "NEUF", "PLAT"],
    points: [
      [1000, [150, -20, null, 0]],
      [2000, [-10, -600, 1200, 0]],
      [3000, [null, null, null, 0]],
    ],
  };

  it("chaque point retrouve ses propres cryptos, sans celles qui n'étaient pas cotées", () => {
    const first = moment(movesAt(h, 1000)!)!;
    expect(first.up).toEqual([{ coin: "BTC", change: 0.015 }]);
    expect(first.down).toEqual([{ coin: "ETH", change: -0.002 }]);
    const second = moment(movesAt(h, 2000)!)!;
    expect(second.up.map((x) => x.coin)).toEqual(["NEUF"]);
    expect(second.down.map((x) => x.coin)).toEqual(["ETH", "BTC"]); // la plus forte baisse d'abord
    expect(movesAt(h, 1500)).toBeNull();
  });

  it("la courbe dit exactement la même chose que les listes", () => {
    const s = breadthSeries(h);
    expect(s.map((p) => p.t)).toEqual([1000, 2000]); // rien n'a bougé au troisième : pas de part
    s.forEach((p) => expect(p.v * INDICATORS.breadth.scale).toBeCloseTo(moment(movesAt(h, p.t)!)!.share!, 9));
  });
});
