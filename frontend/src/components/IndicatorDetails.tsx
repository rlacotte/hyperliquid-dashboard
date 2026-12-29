import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { fmtAgo, fmtUsdLarge } from "../format";
import {
  breadthSeries, extremeStreak, fmtChange, INDICATORS, seriesStats, type IndicatorKey,
} from "../indicators";
import type { BreadthHistory, GlobalMetrics, HistoryPoint } from "../types";
import { AreaChart } from "./AreaChart";
import { BreadthMoment } from "./BreadthMoment";
import { IndicatorMoment } from "./IndicatorMoment";
import { Fact } from "./Detail";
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
  // Part des cryptos en hausse : la courbe vient des relevés par crypto.
  const [moments, setMoments] = useState<Record<number, BreadthHistory>>({});
  /** Date choisie sur le graphique. */
  const [picked, setPicked] = useState<number | null>(null);
  const byCoin = id === "breadth";

  // La série de 30 jours sert aussi aux repères (étendue, rang, variations).
  useEffect(() => {
    let alive = true;
    [LONGEST, hours].forEach((h, i, all) => {
      if (series[h] || all.indexOf(h) !== i) return;
      const load = byCoin
        ? api.breadth(h).then((b) => {
            if (alive) setMoments((m) => ({ ...m, [h]: b }));
            return breadthSeries(b);
          })
        : api.history(ind.metric, h).then((r) => r.points);
      load
        .then((points) => {
          if (!alive) return;
          setFailed(false);
          setSeries((s) => ({ ...s, [h]: points.map((p) => ({ t: p.t, v: p.v * ind.scale })) }));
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
                onClick={() => {
                  setHours(p.hours);
                  setPicked(null);
                }}
                aria-pressed={hours === p.hours}
                className={`rounded px-2 py-0.5 text-[11px] ${hours === p.hours ? "bg-blue-600 text-white" : "text-gray-400 hover:bg-bg-hover"}`}
              >
                {p.label}
              </button>
            ))}
          </div>
          {points ? (
            <AreaChart points={points} height={170} format={ind.format} range={ind.range} onPick={setPicked} picked={picked} />
          ) : (
            <div className="flex h-[170px] items-center justify-center text-gray-500">{failed ? "Historique indisponible pour l'instant." : "Chargement…"}</div>
          )}
        </div>
        <div className="min-w-0 md:order-last md:col-span-2">
          {id === "breadth" ? (
            <BreadthMoment history={moments[hours]} picked={picked} onReset={() => setPicked(null)} />
          ) : (
            <IndicatorMoment id={id} ind={ind} data={data} points={points} hours={hours} picked={picked} onReset={() => setPicked(null)} />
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
          <Extra id={id} data={data} />
        </div>
      </div>
      <p className="mt-3 max-w-4xl leading-relaxed text-gray-500">
        <span className="text-gray-300">Comment le lire.</span> {ind.reading} Source : {ind.source} Mis à jour il y a {fmtAgo(data.ts)}.
      </p>
    </DetailsPanel>
  );
}

/** Repères du moment qui ne dépendent pas du point choisi. */
function Extra({ id, data }: { id: IndicatorKey; data: GlobalMetrics }) {
  if (id === "fear_greed") {
    const s = extremeStreak(data.fear_greed?.history ?? []);
    if (!s) return null;
    return (
      <p className="text-gray-300">
        En {s.zone} extrême depuis {s.whole ? "au moins " : ""}
        {s.days} jour{s.days > 1 ? "s" : ""}.
      </p>
    );
  }
  if (id === "marketcap" && data.coingecko) {
    return <Fact label="Échangé sur 24 h, toutes plateformes">{fmtUsdLarge(data.coingecko.total_volume_usd)}</Fact>;
  }
  if ((id === "open_interest" || id === "volume") && data.hl_open_interest_usd > 0) {
    return <Fact label="Volume 24 h / open interest">{(data.hl_volume_24h_usd / data.hl_open_interest_usd).toFixed(2)}×</Fact>;
  }
  return null;
}
