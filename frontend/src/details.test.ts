/** Calculs des panneaux de détail, page par page. */
import { describe, expect, it } from "vitest";
import { arbPlan, buildArbRows } from "./funding";
import type { Distribution } from "./outcomes";
import { impliedMedian, priceAtSurvival } from "./outcomes";
import { buildPanel, calibrate, parseMatrix, toLog, tokenHistory, tokenParts, typicalError, type RawMatrix, type Token } from "./scenario";
import type { RevenueRow } from "./revenue";
import { exclusionReason } from "./selection";
import { perpTakerFee } from "./hl/client";
import { basis, netVerdict, triggerText, type HorizonStats } from "./signals";
import { averageEntry, inBucket, positionLines, turnover, type LeaderRow, type TrackedPosition } from "./smartmoney";
import { topTakers, type Order } from "./tape";
import { exposureSplit, liquidatedBy, pnlAfter } from "./wallet";

describe("signaux", () => {
  const rules = {
    price_change: { warn: 0.05, crit: 0.1, window_min: 60 },
    funding_rate: { warn: 0.0005, crit: 0.001 },
  };
  it("déclencheur en clair, avec les seuils du serveur", () => {
    expect(triggerText("price_change", -1, rules)).toBe("Le prix baisse d'au moins 5 % en 60 min. Critique à partir de 10 %.");
    expect(triggerText("funding_rate", -1, rules)).toContain("passe sous −0,05 % par heure : les vendeurs (shorts)");
    expect(triggerText("volume", 0, rules)).toBeNull();
    expect(triggerText("price_change", 1, undefined)).toBeNull();
  });

  it("base du verdict : les autres marchés d'abord, la référence sinon", () => {
    const h: HorizonStats = { n: 30, n_vs_btc: 29, n_days: 25, mean_vs_btc: -0.01, excess_ci: [-0.02, 0], matched_n: 28, matched_days: 24, diff: -0.004, diff_median: -0.003, diff_ci: [-0.01, 0.002] };
    expect(basis(h)).toMatchObject({ mean: -0.004, n: 28, days: 24, peers: true });
    expect(basis({ ...h, diff: undefined, matched_n: 0 })).toMatchObject({ mean: -0.01, n: 29, days: 25, median: null, peers: false });
    expect(basis({ n: 0 })).toBeNull();
  });
});

describe("arbitrage de funding", () => {
  // Hyperliquid paie chaque heure, Binance toutes les 8 h.
  const v = (rate: string, h: number) => ({ fundingRate: rate, nextFundingTime: 0, fundingIntervalHours: h });
  const [row] = buildArbRows([["X", [["HlPerp", v("-0.0005", 1)], ["BinPerp", v("0.0001", 8)]]]]);

  it("chaque jambe encaisse ou paie selon son sens", () => {
    const p = arbPlan(row, "taker", 10_000)!;
    // Short Binance (+0,01 % / 8 h) : +3 $/jour. Long Hyperliquid à taux négatif (−0,05 %/h) : +120 $/jour.
    expect(p.legs.map((l) => [l.venue, l.side])).toEqual([["BinPerp", "short"], ["HlPerp", "long"]]);
    expect(p.legs[0].perDay).toBeCloseTo(3, 6);
    expect(p.legs[1].perDay).toBeCloseTo(120, 6);
    expect(p.fee).toBeCloseTo(2 * (0.0005 + 0.00045) * 10_000, 6);
    expect(p.net[1].usd).toBeCloseTo(123 * 7 - 19, 6);
    // Le seuil de rentabilité annoncé est bien celui où le net s'annule.
    expect(p.perDay * p.breakEven!).toBeCloseTo(p.fee, 6);
  });
  it("pas de paire, pas de calcul", () => expect(arbPlan({ coin: "Y", rates: {}, short: null, long: null, spreadApr: 0 }, "taker", 1)).toBeNull());
});

describe("score des revenus", () => {
  const row = { symbol: "A", listed: "perp", tab: "dex", rev_30d: 1e6, mcap: 1e9, fdv: 1e9, price: 1 } as RevenueRow;
  it("dit pourquoi un token n'est pas noté", () => {
    expect(exclusionReason(row, undefined)).toBeNull();
    expect(exclusionReason({ ...row, listed: "spot" }, undefined)).toContain("spot");
    expect(exclusionReason({ ...row, tab: "l1" }, undefined)).toContain("L1");
    expect(exclusionReason({ ...row, mcap: 1e6 }, undefined)).toContain("50 M$");
    expect(exclusionReason({ ...row, rev_30d: 1000 }, undefined)).toContain("1 M$");
  });
});

describe("scénarios", () => {
  it("part du BTC et dérive propre se composent en la prévision", () => {
    const t = { betaAdj: 0.9, driftAdj: -0.002 } as Token;
    const p = tokenParts(t, toLog(0.2), 26);
    expect((1 + p.fromBtc) * (1 + p.fromDrift)).toBeCloseTo(1 + p.total, 9);
    expect(p.fromBtc).toBeGreaterThan(0);
    expect(p.fromDrift).toBeLessThan(0);
  });

  it("un token qui dépasse toujours la prévision n'en déplace pas la fourchette", () => {
    const W = 200;
    let seed = 7;
    const noise = () => ((seed = (seed * 16807) % 2147483647) / 2147483647 - 0.5) * 1200;
    const btc = Array.from({ length: W }, noise);
    const coins = [{ c: "BTC", r: btc }, ...Array.from({ length: 30 }, (_, k) => ({ c: `C${k}`, r: btc.map((x) => 0.9 * x + noise() + (k === 0 ? 250 : 0)) }))];
    const m = parseMatrix({ ts: 0, anchor_day: 20_000, weeks: W, coins } as RawMatrix);
    const panel = buildPanel(m, 26, 0);
    const cal = calibrate(panel, 26);
    const e = typicalError(panel, cal, 26)!;
    expect(e.p10).toBeLessThan(0); // la prévision reste dans la fourchette…
    expect(e.p90).toBeGreaterThan(0);
    expect(typicalError(panel.slice(0, 2), cal, 26)).toBeNull(); // …et rien n'est annoncé sur trop peu de cas
  });

  it("erreurs passées d'un token : nulles quand il suit exactement le modèle", () => {
    const W = 150;
    const btc = Array.from({ length: W }, (_, i) => Math.round(400 * Math.sin(i / 3)));
    const coins = [{ c: "BTC", r: btc }, ...Array.from({ length: 20 }, (_, k) => ({ c: `C${k}`, r: btc.map((x) => x * (1 + k / 10) + (k - 10) * 3) }))]; // bêta ET dérive propres, sinon la calibration est indéterminée
    const m = parseMatrix({ ts: 0, anchor_day: 20_000, weeks: W, coins } as RawMatrix);
    const panel = buildPanel(m, 13, 0);
    expect(calibrate(panel, 13)).toMatchObject({ kappa: expect.closeTo(1, 6), lambda: expect.closeTo(1, 6) });
    const h = tokenHistory(m, panel, calibrate(panel, 13), 13, "C5")!;
    expect(h.windows).toBeGreaterThan(50);
    expect(h.independent).toBeLessThan(h.windows / 5);
    expect(Math.abs(h.medianError)).toBeLessThan(0.01);
    const e = typicalError(panel, calibrate(panel, 13), 13)!;
    expect(e.tokens).toBe(20);
    expect(Math.abs(e.p10)).toBeLessThan(0.01);
    expect(e.p90).toBeGreaterThanOrEqual(e.p10);
    expect(h.rightSide).toBeGreaterThan(0.95);
    expect(tokenHistory(m, panel, calibrate(panel, 13), 13, "ABSENT")).toBeNull();
  });
});

describe("smart money", () => {
  const pos = (side: "long" | "short", size: number, entryPx: number, liqPx: number | null): TrackedPosition => ({ address: "0x1", coin: "BTC", side, size, notional: size * 100, entryPx, liqPx, leverage: 5 });
  const list = [pos("long", 1, 80, 60), pos("short", 3, 80, 125), pos("long", 3, 120, null)];
  it("gain du point de vue du trader, et tri par taille", () => {
    const l = positionLines(list, 100);
    expect(l.map((p) => p.size)).toEqual([3, 3, 1]);
    expect(l[0]).toMatchObject({ side: "short", gain: -0.25, liqDistance: 0.25 });
    expect(l[2].gain).toBeCloseTo(0.25, 9);
    expect(l[1].liqDistance).toBeNull();
    expect(positionLines(list, undefined)[0].gain).toBeNull();
  });
  it("entrée moyenne pondérée par la taille, par camp", () => {
    expect(averageEntry(list, "long")).toBe(110);
    expect(averageEntry(list, "short")).toBe(80);
    expect(averageEntry([], "long")).toBeNull();
  });
  it("positions d'un palier de liquidation", () => {
    expect(inBucket(list, 100, { fromPct: 0.24, toPct: 0.26 })).toEqual([list[1]]);
    expect(inBucket(list, 100, { fromPct: 0, toPct: 0.02 })).toEqual([]);
  });
  it("rotation du capital", () => {
    expect(turnover({ av: 1e6, vm: 5e7 } as LeaderRow)).toBe(50);
    expect(turnover({ av: 0, vm: 1 } as LeaderRow)).toBeNull();
  });
});

describe("flux live", () => {
  it("initiateurs classés par volume, sur la fenêtre et le coin demandés", () => {
    const o = (taker: string, side: "A" | "B", notional: number, time: number, coin = "ETH") => ({ taker, side, notional, time, coin }) as Order;
    const orders = [o("a", "B", 100, 10), o("a", "A", 30, 11), o("b", "A", 90, 12), o("a", "B", 999, 1), o("c", "B", 999, 12, "BTC")];
    expect(topTakers(orders, "ETH", 5)).toEqual([
      { taker: "a", net: 70, gross: 130, orders: 2 },
      { taker: "b", net: -90, gross: 90, orders: 1 },
    ]);
  });
});

describe("wallet", () => {
  const long = { side: "long" as const, notional: 1000, upnl: 50, liqDistance: 0.08 };
  const short = { side: "short" as const, notional: 400, upnl: -10, liqDistance: null };
  it("exposition nette", () => expect(exposureSplit([long, short])).toEqual({ long: 1000, short: 400, net: 600 }));
  it("PnL après un mouvement, dans le bon sens", () => {
    expect(pnlAfter(long, -0.05)).toBeCloseTo(0, 9);
    expect(pnlAfter(short, -0.05)).toBeCloseTo(10, 9);
  });
  it("liquidation seulement dans le sens défavorable", () => {
    expect(liquidatedBy(long, -0.1)).toBe(true);
    expect(liquidatedBy(long, 0.1)).toBe(false);
    expect(liquidatedBy(short, 0.5)).toBe(false);
  });
});

describe("prédictions", () => {
  const d = { thresholds: [80, 100, 120], survival: [0.95, 0.5, 0.1] } as Distribution;
  it("prix pour une probabilité donnée", () => {
    expect(impliedMedian(d)).toBe(100);
    expect(priceAtSurvival(d, 0.9)!).toBeCloseTo(80 + (0.05 / 0.45) * 20, 9);
    expect(priceAtSurvival(d, 0.1)).toBe(120);
    expect(priceAtSurvival(d, 0.05)).toBeNull();
  });
});

describe("résultat net d'un signal", () => {
  const net = (over = {}) => ({ side: -1 as const, price: 0.031, funding: -0.013, fees: -0.0018, slip: -0.004, mean: 0.0122, median: 0.011, ci: [0.001, 0.023] as [number, number], win: 0.58, n: 300, days: 100, live: 0, ...over });
  const h = (over = {}): HorizonStats => ({ n: 300, net: net(over) });

  it("gain établi seulement si l'intervalle ET le trade médian gagnent", () => {
    expect(netVerdict(h(), 60)).toMatchObject({ tone: "positive", significant: true, text: "Gain net établi, vendre, couvert en BTC : +1.22 % par trade (entre +0.10 % et +2.30 %)" });
    expect(netVerdict(h({ ci: [-0.001, 0.025] }), 60)).toMatchObject({ tone: "neutral", significant: false });
    expect(netVerdict(h({ median: -0.002 }), 60).significant).toBe(false);
  });
  it("perdant dans les deux sens", () => {
    const v = netVerdict(h({ side: 1, mean: -0.006, median: -0.004, ci: [-0.009, -0.003] }), 60, null);
    expect(v.tone).toBe("negative");
    expect(v.text).toContain("Perdant dans les deux sens. Le moins mauvais, acheter :");
  });
  it("mêmes garde-fous que le verdict, et calcul partiel annoncé", () => {
    expect(netVerdict(h({ n: 19 }), 60).text).toContain("épisodes");
    expect(netVerdict(h({ days: 19 }), 60).text).toContain("jours");
    expect(netVerdict(h(), 2).text).toContain("non généralisable");
    expect(netVerdict({ n: 300, net_cover: 0.426 }, 60).text).toBe("Calcul en cours : funding relevé pour 42 % des épisodes");
    expect(netVerdict({ n: 300 }, 60).tone).toBe("unknown");
  });
});

describe("frais HIP-3", () => {
  it("barème officiel, growth mode compris", () => {
    expect(perpTakerFee({}, "")).toBe(0.00045);
    expect(perpTakerFee({ growthMode: "enabled", deployerFeeScale: "1.0" }, "xyz")).toBeCloseTo(0.00009, 9);
    expect(perpTakerFee({ deployerFeeScale: "0.5" }, "io")).toBeCloseTo(0.000675, 9);
  });
});
