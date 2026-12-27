import { useEffect, useMemo, useState, type ReactNode } from "react";
import { api } from "../api";
import { colorPct, fmtAgo, fmtPct, fmtUsdLarge, fundingApr } from "../format";
import { usePolling } from "../hooks/usePolling";
import {
  breadth, capShares, extremes, extremeStreak, fmtChange, INDICATORS, MIN_SIZE_USD, seriesStats, topShares,
  type IndicatorKey, type Share,
} from "../indicators";
import type { AssetMarket, GlobalMetrics, HistoryPoint } from "../types";
import { AreaChart } from "./AreaChart";
import { DetailsPanel } from "./DetailsPanel";

const PERIODS = [
  { hours: 24, label: "24 h" },
  { hours: 168, label: "7 j" },
  { hours: 720, label: "30 j" },
];
const LONGEST = 720;
/** Période ouverte par défaut, donc toujours chargée. Un point toutes les
 *  34 min, contre 2 h 24 sur 30 jours : assez fin pour une variation sur 24 h. */
const DEFAULT = 168;

/** Séries déjà chargées, par période : revenir sur un bouton ne recharge rien. */
type Series = Record<number, HistoryPoint[]>;

export function IndicatorDetails({ id, data, onClose }: { id: IndicatorKey; data: GlobalMetrics; onClose: () => void }) {
  const ind = INDICATORS[id];
  const [hours, setHours] = useState(DEFAULT);
  const [series, setSeries] = useState<Series>({});
  const [failed, setFailed] = useState(false);

  // La série de 30 jours sert aussi aux repères (étendue, rang, variations).
  useEffect(() => {
    let alive = true;
    [LONGEST, hours].forEach((h, i, all) => {
      if (series[h] || all.indexOf(h) !== i) return;
      api
        .history(ind.metric, h)
        .then((r) => {
          if (!alive) return;
          setFailed(false);
          setSeries((s) => ({ ...s, [h]: r.points.map((p) => ({ t: p.t, v: p.v * ind.scale })) }));
        })
        .catch(() => alive && setFailed(true));
    });
    return () => {
      alive = false;
    };
    // `series` volontairement absent : il ne sert qu'à éviter un rechargement.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ind, hours]);

  const current = ind.current(data);
  const long = series[LONGEST];
  const stats = useMemo(
    () => (long && current !== null ? seriesStats(long, current, ind.change, data.ts) : null),
    [long, current, ind, data.ts]
  );
  const week = series[DEFAULT];
  const change24h = ind.change24h
    ? ind.change24h(data)
    : week && current !== null
      ? (seriesStats(week, current, ind.change, data.ts)?.change24h ?? null)
      : null;
  const points = series[hours];

  return (
    <DetailsPanel
      onClose={onClose}
      title={
        <>
          {ind.title} {current !== null && <span className="ml-1 font-normal text-gray-400">{ind.format(current)}</span>}
        </>
      }
    >
      <p className="max-w-4xl leading-relaxed text-gray-300">{ind.measures}</p>
      <div className="mt-3 grid gap-4 md:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div className="min-w-0">
          <div className="mb-1.5 flex gap-1">
            {PERIODS.map((p) => (
              <button
                key={p.hours}
                type="button"
                onClick={() => setHours(p.hours)}
                aria-pressed={hours === p.hours}
                className={`rounded px-2 py-0.5 text-[11px] ${hours === p.hours ? "bg-blue-600 text-white" : "text-gray-400 hover:bg-bg-hover"}`}
              >
                {p.label}
              </button>
            ))}
          </div>
          {points ? (
            <AreaChart points={points} height={170} format={ind.format} />
          ) : (
            <div className="flex h-[170px] items-center justify-center text-gray-500">{failed ? "Historique indisponible pour l'instant." : "Chargement…"}</div>
          )}
        </div>
        <div className="min-w-0 space-y-3">
          {stats && (
            <div className="grid grid-cols-2 gap-x-4 gap-y-1.5">
              <Fact label="Sur 24 h">{fmtChange(ind, change24h)}</Fact>
              <Fact label="Sur 7 jours">{fmtChange(ind, stats.change7d)}</Fact>
              <Fact label={`Plus bas, ${Math.round(stats.days)} j`}>{ind.format(stats.min)}</Fact>
              <Fact label={`Plus haut, ${Math.round(stats.days)} j`}>{ind.format(stats.max)}</Fact>
              <p className="col-span-2 text-gray-500">
                Plus haut que {Math.round(stats.rank * 100)}&nbsp;% des {Math.round(stats.days)} derniers jours.
              </p>
            </div>
          )}
          <Breakdown id={id} data={data} />
        </div>
      </div>
      <p className="mt-3 max-w-4xl leading-relaxed text-gray-500">
        <span className="text-gray-300">Comment le lire.</span> {ind.reading} Source : {ind.source} Mis à jour il y a {fmtAgo(data.ts)}.
      </p>
    </DetailsPanel>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-2">
      <span className="text-gray-500">{label}</span>
      <span className="whitespace-nowrap font-semibold tabular-nums text-gray-200">{children}</span>
    </div>
  );
}

function Breakdown({ id, data }: { id: IndicatorKey; data: GlobalMetrics }) {
  if (id === "fear_greed") return <Streak history={data.fear_greed?.history ?? []} />;
  if (id === "marketcap" || id === "dominance") {
    if (!data.coingecko) return null;
    return (
      <>
        <Shares title="Répartition" rows={capShares(data.coingecko)} />
        {id === "marketcap" && <Fact label="Échangé sur 24 h, toutes plateformes">{fmtUsdLarge(data.coingecko.total_volume_usd)}</Fact>}
      </>
    );
  }
  return <MarketBreakdown id={id} data={data} />;
}

function Streak({ history }: { history: number[] }) {
  const s = extremeStreak(history);
  if (!s) return null;
  return (
    <p className="text-gray-300">
      En {s.zone} extrême depuis {s.whole ? "au moins " : ""}
      {s.days} jour{s.days > 1 ? "s" : ""}.
    </p>
  );
}

function MarketBreakdown({ id, data }: { id: "open_interest" | "volume" | "funding" | "breadth"; data: GlobalMetrics }) {
  const markets = usePolling(() => api.markets(), 60_000);
  const assets = markets.data?.assets;
  if (!assets) return <p className="text-gray-500">{markets.error ? "Détail par crypto indisponible." : "Chargement du détail…"}</p>;

  if (id === "open_interest" || id === "volume") {
    const ratio = data.hl_open_interest_usd > 0 ? data.hl_volume_24h_usd / data.hl_open_interest_usd : null;
    return (
      <>
        <Shares title="Les 5 plus gros marchés" rows={topShares(assets, id === "volume" ? "day_ntl_vlm" : "open_interest_usd")} />
        {ratio !== null && <Fact label="Volume 24 h / open interest">{ratio.toFixed(2)}×</Fact>}
      </>
    );
  }
  if (id === "funding") {
    const x = extremes(assets, "funding");
    const apr = (a: AssetMarket) => {
      const v = fundingApr(a.funding) * 100;
      return `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(Math.abs(v) >= 100 ? 0 : 1)}\u00a0%/an`;
    };
    return <Pairs left="Les plus élevés" right="Les plus bas" x={x} show={apr} tone={(a) => colorPct(a.funding)} by="d'open interest" />;
  }
  const b = breadth(assets);
  return (
    <>
      {b && (
        <div className="grid grid-cols-2 gap-x-4 gap-y-1.5">
          <Fact label="Variation médiane">{fmtPct(b.median)}</Fact>
          <Fact label="Cryptos suivies">{b.n}</Fact>
          <Fact label="Au-dessus de +5 %">{b.up5}</Fact>
          <Fact label="En dessous de −5 %">{b.down5}</Fact>
        </div>
      )}
      <Pairs
        left="Plus fortes hausses"
        right="Plus fortes baisses"
        x={extremes(assets, "change_24h_pct")}
        show={(a) => fmtPct(a.change_24h_pct)}
        tone={(a) => colorPct(a.change_24h_pct)}
        by="de volume"
      />
    </>
  );
}

function Shares({ title, rows }: { title: string; rows: Share[] }) {
  return (
    <div>
      <div className="mb-1 text-[11px] text-gray-500">{title}</div>
      <ul className="space-y-1">
        {rows.map((r) => (
          <li key={r.label}>
            <div className="flex items-baseline justify-between gap-2 tabular-nums">
              <span className="truncate text-gray-300">{r.label}</span>
              <span className="whitespace-nowrap">
                {fmtUsdLarge(r.value)} <span className="inline-block w-11 text-right text-gray-200">{(r.share * 100).toFixed(1)}&nbsp;%</span>
              </span>
            </div>
            <div className="mt-0.5 h-1 overflow-hidden rounded-full bg-bg-hover">
              <div className="h-full bg-blue-500/70" style={{ width: `${r.share * 100}%` }} />
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Pairs({ left, right, x, show, tone, by }: {
  left: string;
  right: string;
  x: { high: AssetMarket[]; low: AssetMarket[] };
  show: (a: AssetMarket) => string;
  tone: (a: AssetMarket) => string;
  by: string;
}) {
  const column = (title: string, list: AssetMarket[]) => (
    <div className="min-w-0">
      <div className="mb-1 text-[11px] text-gray-500">{title}</div>
      <ul className="space-y-0.5">
        {list.map((a) => (
          <li key={a.coin} className="flex items-baseline justify-between gap-2 tabular-nums">
            <span className="truncate text-gray-300">{a.coin}</span>
            <span className={`whitespace-nowrap ${tone(a)}`}>{show(a)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
  return (
    <div>
      <div className="grid grid-cols-2 gap-4">
        {column(left, x.high)}
        {column(right, x.low)}
      </div>
      <p className="mt-1 text-[11px] text-gray-600">Cryptos avec au moins {fmtUsdLarge(MIN_SIZE_USD)} {by}.</p>
    </div>
  );
}
