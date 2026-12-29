import { useEffect, useState, type ReactNode } from "react";
import { api } from "../api";
import { colorPct, fmtUsdLarge } from "../format";
import { usePolling } from "../hooks/usePolling";
import {
  capShares, COIN_FIELD, coinValues, fmtApr, fmtChange, fmtMoment, liveValues, moodLabel, nearest, sinceThen, splitFunding, valueShares,
  type CoinValue, type Indicator, type IndicatorKey, type Share,
} from "../indicators";
import type { CoinHistory, GlobalMetrics, HistoryPoint } from "../types";

type Key = Exclude<IndicatorKey, "breadth">;

/**
 * Ce qui compose l'indicateur au point choisi sur son graphique, ou en ce moment.
 * La valeur du titre est celle de la courbe ; les listes viennent du relevé le
 * plus proche.
 */
export function IndicatorMoment({ id, ind, data, points, hours, picked, onReset }: {
  id: Key;
  ind: Indicator;
  data: GlobalMetrics;
  points: HistoryPoint[] | undefined;
  hours: number;
  picked: number | null;
  onReset: () => void;
}) {
  const point = picked !== null && points ? nearest(points, picked, 1000) : null;
  const current = ind.current(data);
  const value = point ? point.v : current;
  return (
    <div data-moment>
      <div className="flex min-h-[3.25rem] flex-wrap content-start items-center gap-x-4 gap-y-0.5 border-t border-bg-border pt-2 sm:min-h-[1.75rem]">
        <span className="font-semibold text-gray-200">
          {point ? fmtMoment(point.t) : "En ce moment"}
          {value !== null && <span className="ml-1.5 font-normal text-gray-400">{ind.format(value)}</span>}
        </span>
        {point ? (
          <>
            {current !== null && (
              <span>
                Depuis <span className="text-gray-200">{fmtChange(ind, sinceThen(ind, point.v, current))}</span>
              </span>
            )}
            <button type="button" onClick={onReset} className="rounded bg-bg-hover px-2 py-0.5 text-[11px] text-gray-200 hover:text-white">
              Revenir à maintenant
            </button>
          </>
        ) : (
          <span className="text-gray-500">Parcourez le graphique pour voir un autre moment.</span>
        )}
      </div>
      <div className="mt-2">
        {id === "fear_greed" ? (
          value !== null && <p className="text-gray-300">{moodLabel(value)}</p>
        ) : id === "marketcap" || id === "dominance" ? (
          <Caps data={data} hours={hours} at={point?.t ?? null} />
        ) : (
          <Coins key={id} id={id} hours={hours} at={point?.t ?? null} />
        )}
      </div>
    </div>
  );
}

/** Séries chargées au premier survol, une fois par période. */
function useOnce<T>(key: string, wanted: boolean, load: () => Promise<T>): { value: T | undefined; failed: boolean } {
  const [got, setGot] = useState<Record<string, T>>({});
  const [failed, setFailed] = useState("");
  useEffect(() => {
    if (!wanted || got[key]) return;
    let alive = true;
    load()
      .then((v) => alive && setGot((g) => ({ ...g, [key]: v })))
      .catch(() => alive && setFailed(key));
    return () => {
      alive = false;
    };
    // `got` et `load` volontairement absents : seule la clé décide d'un chargement.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, wanted]);
  return { value: got[key], failed: failed === key };
}

const Muted = ({ children }: { children: ReactNode }) => <p className="text-gray-500">{children}</p>;

/** Écart admis entre le point de la courbe et le relevé : un pas de la courbe. */
const tolerance = (hours: number) => Math.max(12 * 60_000, (hours * 3600_000) / 300 + 90 * 60_000 * (hours / 720) + 15 * 60_000);

function Caps({ data, hours, at }: { data: GlobalMetrics; hours: number; at: number | null }) {
  const { value: past, failed } = useOnce(`${hours}`, at !== null, () =>
    Promise.all(["total_marketcap_usd", "btc_dominance", "eth_dominance"].map((m) => api.history(m, hours).then((r) => r.points)))
  );
  if (at === null) return data.coingecko ? <Bars rows={capShares(data.coingecko)} /> : <Muted>Répartition indisponible.</Muted>;
  if (!past) return <Muted>{failed ? "Répartition indisponible." : "Chargement du détail…"}</Muted>;
  const [total, btc, eth] = past.map((s) => nearest(s, at, tolerance(hours)));
  if (!total || !btc) return <Muted>Pas de relevé à cette date.</Muted>;
  return <Bars rows={capShares({ total_marketcap_usd: total.v, btc_dominance: btc.v, eth_dominance: eth ? eth.v : null })} />;
}

function Bars({ rows }: { rows: Share[] }) {
  return (
    <ul className="max-w-2xl space-y-1">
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
  );
}

function Coins({ id, hours, at }: { id: keyof typeof COIN_FIELD; hours: number; at: number | null }) {
  const markets = usePolling(() => api.markets(), 60_000);
  const { value: past, failed } = useOnce<CoinHistory>(`${hours}`, at !== null, () => api.byCoin(COIN_FIELD[id], hours));

  let values: CoinValue[] | null;
  if (at === null) {
    if (!markets.data) return <Muted>{markets.error ? "Détail par crypto indisponible." : "Chargement du détail…"}</Muted>;
    values = liveValues(markets.data.assets, id);
  } else {
    if (!past) return <Muted>{failed ? "Détail par crypto indisponible." : "Chargement du détail…"}</Muted>;
    values = coinValues(past, at, tolerance(hours), id);
  }
  if (!values) {
    return (
      <div className="h-[13.25rem]">
        <Muted>
          Pas de détail par crypto à cette date
          {id === "open_interest" ? " : l'open interest passé n'est publié nulle part, nos relevés commencent le 22 décembre 2026." : "."}
        </Muted>
      </div>
    );
  }

  if (id === "funding") {
    const { longs, shorts } = splitFunding(values);
    return (
      <div className="grid grid-cols-2 gap-4">
        <List title="Les acheteurs paient" n={longs.length} rows={longs.map((r) => ({ coin: r.coin, text: fmtApr(r.value), tone: colorPct(r.value) }))} />
        <List title="Les vendeurs paient" n={shorts.length} rows={shorts.map((r) => ({ coin: r.coin, text: fmtApr(r.value), tone: colorPct(r.value) }))} />
      </div>
    );
  }
  const rows = valueShares(values);
  return (
    <List
      wide
      title="Cryptos, de la plus grosse à la plus petite :"
      n={rows.length}
      rows={rows.map((r) => ({ coin: r.label, text: fmtUsdLarge(r.value), extra: `${(r.share * 100).toFixed(1)}\u00a0%` }))}
    />
  );
}

function List({ title, n, rows, wide }: { title: string; n: number; rows: { coin: string; text: string; extra?: string; tone?: string }[]; wide?: boolean }) {
  return (
    <div className="min-w-0">
      <div className="mb-1 truncate text-[11px] text-gray-500">
        {title} <span className="font-semibold text-gray-300">{n}</span>
      </div>
      <ul
        className={`grid h-48 auto-rows-min content-start gap-x-6 gap-y-0.5 overflow-y-auto pr-2 ${
          wide ? "grid-cols-1 sm:grid-cols-3 lg:grid-cols-5" : "grid-cols-1 sm:grid-cols-2 lg:grid-cols-3"
        }`}
      >
        {rows.map((r) => (
          <li key={r.coin} className="flex items-baseline justify-between gap-2 tabular-nums">
            <span className="truncate text-gray-300">{r.coin}</span>
            <span className={`whitespace-nowrap ${r.tone ?? ""}`}>
              {r.text}
              {r.extra && <span className="inline-block w-12 text-right text-gray-200">{r.extra}</span>}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
