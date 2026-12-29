import { api } from "../api";
import { colorPct, fmtPct } from "../format";
import { usePolling } from "../hooks/usePolling";
import { fmtMoment, liveMoves, moment, movesAt, type Move } from "../indicators";
import type { BreadthHistory } from "../types";

/**
 * Cryptos en hausse et en baisse au point choisi sur le graphique, ou en ce
 * moment. Hauteur fixe : les listes changent à chaque mouvement du curseur, la
 * page ne doit pas sauter avec elles.
 */
export function BreadthMoment({ history, picked, onReset }: { history: BreadthHistory | undefined; picked: number | null; onReset: () => void }) {
  const markets = usePolling(() => api.markets(), 60_000);
  const past = picked !== null && history ? movesAt(history, picked) : null;
  const m = moment(past ?? (markets.data ? liveMoves(markets.data.assets) : []));
  if (!m) return <p className="text-gray-500">{markets.error ? "Détail par crypto indisponible." : "Chargement du détail…"}</p>;

  return (
    <div data-breadth>
      <div className="flex min-h-[1.75rem] flex-wrap items-center gap-x-4 gap-y-0.5 border-t border-bg-border pt-2">
        <span className="font-semibold text-gray-200">
          {past && picked !== null ? fmtMoment(picked) : "En ce moment"}
          {m.share !== null && <span className="ml-1.5 font-normal text-gray-400">{m.share.toFixed(0)}&nbsp;% en hausse</span>}
        </span>
        <span>
          Variation médiane <span className={colorPct(m.median)}>{fmtPct(m.median)}</span>
        </span>
        {past ? (
          <button type="button" onClick={onReset} className="rounded bg-bg-hover px-2 py-0.5 text-[11px] text-gray-200 hover:text-white">
            Revenir à maintenant
          </button>
        ) : (
          <span className="text-gray-500">Parcourez le graphique pour voir un autre moment.</span>
        )}
      </div>
      <div className="mt-2 grid grid-cols-2 gap-4">
        <List title="En hausse" moves={m.up} strong={m.up5} limit="≥ +5" tone="text-green-400" />
        <List title="En baisse" moves={m.down} strong={m.down5} limit="≤ −5" tone="text-red-400" />
      </div>
    </div>
  );
}

function List({ title, moves, strong, limit, tone }: { title: string; moves: Move[]; strong: number; limit: string; tone: string }) {
  return (
    <div className="min-w-0">
      <div className="mb-1 truncate text-[11px] text-gray-500">
        {title} <span className={`font-semibold ${tone}`}>{moves.length}</span>
        {strong > 0 && `, dont ${strong} ${limit}\u00a0%`}
      </div>
      <ul className="grid h-48 auto-rows-min grid-cols-1 content-start gap-x-5 gap-y-0.5 overflow-y-auto pr-2 sm:grid-cols-2 lg:grid-cols-4">
        {moves.map((a) => (
          <li key={a.coin} className="flex items-baseline justify-between gap-2 tabular-nums">
            <span className="truncate text-gray-300">{a.coin}</span>
            <span className={`whitespace-nowrap ${tone}`}>{fmtPct(a.change)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
