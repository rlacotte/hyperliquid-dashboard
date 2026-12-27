import { colorPct, fmtPct, fmtPrice, fmtUsd, fmtUsdSigned } from "../../format";
import { href } from "../../router";
import { averageEntry, edgeBp, positionLines, PROFILES, turnover, type LeaderRow, type TrackedPosition } from "../../smartmoney";
import { shortAddr } from "../../wallet";
import { Block, Fact, Note } from "../Detail";

const SHOWN = 12;

/** Positions des traders suivis, une ligne chacune. */
export function PositionList({ positions, price }: { positions: TrackedPosition[]; price: number | undefined }) {
  const lines = positionLines(positions, price);
  return (
    <div className="overflow-x-auto">
      <table className="w-full tabular-nums">
        <thead className="text-[11px] text-gray-600">
          <tr>
            <th className="pb-1 text-left font-normal">Trader</th>
            <th className="pb-1 text-left font-normal">Sens</th>
            <th className="pb-1 text-right font-normal">Taille</th>
            <th className="pb-1 pl-3 text-right font-normal">Entrée</th>
            <th className="pb-1 pl-3 text-right font-normal">Gain</th>
            <th className="hidden pb-1 pl-3 text-right font-normal sm:table-cell">Levier</th>
            <th className="hidden pb-1 pl-3 text-right font-normal sm:table-cell">Liquidation</th>
          </tr>
        </thead>
        <tbody>
          {lines.slice(0, SHOWN).map((p) => (
            <tr key={p.address} className="border-t border-bg-border/60">
              <td className="py-1 pr-2">
                <a href={href("wallet", p.address)} className="font-mono text-blue-300 hover:underline">
                  {shortAddr(p.address)}
                </a>
              </td>
              <td className={p.side === "long" ? "text-green-400" : "text-red-400"}>{p.side === "long" ? "Achat" : "Vente"}</td>
              <td className="text-right text-gray-200">{fmtUsd(p.notional)}</td>
              <td className="pl-3 text-right">{fmtPrice(p.entryPx)}</td>
              <td className={`pl-3 text-right ${p.gain === null ? "" : colorPct(p.gain)}`}>{p.gain === null ? "—" : fmtPct(p.gain)}</td>
              <td className="hidden pl-3 text-right sm:table-cell">{p.leverage}×</td>
              <td className="hidden pl-3 text-right sm:table-cell">
                {p.liqPx === null ? "—" : fmtPrice(p.liqPx)}
                {p.liqDistance !== null && <span className="ml-1 text-gray-600">à {(p.liqDistance * 100).toFixed(0)}&nbsp;%</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {lines.length > SHOWN && <p className="mt-1 text-[11px] text-gray-600">Et {lines.length - SHOWN} positions plus petites.</p>}
    </div>
  );
}

export function CoinPositions({ coin, positions, price }: { coin: string; positions: TrackedPosition[]; price: number | undefined }) {
  const gross = positions.reduce((s, p) => s + p.notional, 0);
  const biggest = Math.max(0, ...positions.map((p) => p.notional));
  const entry = (side: "long" | "short") => {
    const e = averageEntry(positions, side);
    if (e === null) return "—";
    const gain = price ? (price / e - 1) * (side === "long" ? 1 : -1) : null;
    return (
      <>
        {fmtPrice(e)} {gain !== null && <span className={`font-normal ${colorPct(gain)}`}>{fmtPct(gain)}</span>}
      </>
    );
  };
  const share = gross > 0 ? biggest / gross : 0;
  return (
    <>
      <div className="grid gap-x-8 gap-y-1 sm:grid-cols-3">
        <Fact label="Entrée moyenne des achats">{entry("long")}</Fact>
        <Fact label="Entrée moyenne des ventes">{entry("short")}</Fact>
        <Fact label="Plus grosse position">{Math.round(share * 100)}&nbsp;% du total</Fact>
      </div>
      <PositionList positions={positions} price={price} />
      {(positions.length < 5 || share > 0.5) && (
        <Note>
          {positions.length < 5 ? `Seulement ${positions.length} trader${positions.length > 1 ? "s" : ""} suivi${positions.length > 1 ? "s" : ""} sur ${coin}` : `Un seul trader pèse plus de la moitié du total sur ${coin}`} : le biais
          reflète un choix individuel, pas un consensus.
        </Note>
      )}
    </>
  );
}

export function TraderDetail({ r }: { r: LeaderRow }) {
  const turn = turnover(r);
  const edge = edgeBp(r);
  const line = (label: string, pnl: number, roi: number) => (
    <Fact label={label} tone={colorPct(pnl)}>
      {fmtUsdSigned(pnl)} <span className="font-normal text-gray-500">{fmtPct(roi)}</span>
    </Fact>
  );
  return (
    <>
      <div className="grid gap-4 md:grid-cols-2">
        <Block title="Résultats">
          <Fact label="24 heures" tone={colorPct(r.pd)}>
            {fmtUsdSigned(r.pd)}
          </Fact>
          {line("7 jours", r.pw, r.rw)}
          {line("30 jours", r.pm, r.rm)}
          {line("Historique", r.pa, r.ra)}
        </Block>
        <Block title="Activité sur 30 jours">
          <Fact label="Valeur du compte">{fmtUsd(r.av)}</Fact>
          <Fact label="Volume échangé">{fmtUsd(r.vm)}</Fact>
          <Fact label="Rotation du capital">{turn === null ? "—" : `${turn < 10 ? turn.toFixed(1) : Math.round(turn)}×`}</Fact>
          <Fact label="Gain par dollar échangé">{edge === null ? "—" : `${edge.toFixed(1)} bp`}</Fact>
        </Block>
      </div>
      <p className="flex flex-wrap items-baseline gap-2">
        <span className={`rounded px-1.5 py-px text-[11px] ${PROFILES[r.pr].tone}`}>{PROFILES[r.pr].label}</span>
        <span>{PROFILES[r.pr].help}</span>
        <a href={href("wallet", r.a)} className="text-blue-300 hover:underline">
          Voir ses positions
        </a>
      </p>
      <Note>Ces résultats sont passés, et le classement ne montre que les comptes qui ont bien fini : les perdants n'y sont pas.</Note>
    </>
  );
}
