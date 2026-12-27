import { useState } from "react";
import { arbPlan, FEES, VENUE_LABEL, type ArbRow, type FeeMode } from "../../funding";
import { colorPct, fmtApr, fmtFunding, fmtUsd, fmtUsdSigned, fundingApr } from "../../format";
import type { Market } from "../../hl/client";
import { Block, Fact, Note } from "../Detail";

const SIZES = [1_000, 10_000, 100_000];

function SizePicker({ value, onChange, label }: { value: number; onChange: (v: number) => void; label: string }) {
  return (
    <div className="flex items-center gap-1.5 text-xs text-gray-500">
      {label}
      {SIZES.map((s) => (
        <button key={s} type="button" aria-pressed={value === s} onClick={() => onChange(s)} className={`rounded px-2 py-0.5 ${value === s ? "bg-blue-600 text-white" : "bg-bg-hover text-gray-400 hover:text-white"}`}>
          {fmtUsd(s).replace(/\.0K/, "K")}
        </button>
      ))}
    </div>
  );
}

/** Ce que rapporte l'écart, jambe par jambe, et combien de temps il faut le tenir. */
export function ArbDetail({ row, feeMode, held }: { row: ArbRow; feeMode: FeeMode; held: string | null }) {
  const [size, setSize] = useState(10_000);
  const p = arbPlan(row, feeMode, size);
  if (!p) return null;
  return (
    <section className="space-y-3 text-xs text-gray-400">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-medium text-gray-300">Ce que rapporte cet écart</h3>
        <SizePicker value={size} onChange={setSize} label="Par jambe" />
      </div>
      <div className="grid gap-4 md:grid-cols-2">
        <Block title="Funding par jour">
          {p.legs.map((l) => (
            <Fact
              key={l.venue}
              label={
                <>
                  <span className={l.side === "short" ? "text-red-300" : "text-green-300"}>{l.side === "short" ? "Vente" : "Achat"}</span> {VENUE_LABEL[l.venue]}{" "}
                  <span className="text-gray-600">
                    {fmtFunding(l.rate)} / {l.intervalHours} h
                  </span>
                </>
              }
              tone={colorPct(l.perDay)}
            >
              {fmtUsdSigned(l.perDay)}
            </Fact>
          ))}
          <div className="border-t border-bg-border pt-1">
            <Fact label="Total par jour" tone={colorPct(p.perDay)}>
              {fmtUsdSigned(p.perDay)}
            </Fact>
          </div>
        </Block>
        <Block title={`Après frais (${feeMode === "taker" ? "ordres au marché" : "ordres limites"})`}>
          <Fact label="Aller-retour des deux jambes">−{fmtUsd(p.fee)}</Fact>
          {p.net.map((n) => (
            <Fact key={n.days} label={`Net après ${n.days} jour${n.days > 1 ? "s" : ""}`} tone={colorPct(n.usd)}>
              {fmtUsdSigned(n.usd)}
            </Fact>
          ))}
        </Block>
      </div>
      <Note>
        {held ? `Cet écart tient depuis ${held} avec cette même paire. ` : "La durée de cet écart n'est pas encore connue. "}
        Le calcul le suppose constant, or il se referme souvent en quelques heures : plus il est grand, moins il dure. Il ignore le glissement à l'entrée et à la sortie, et le risque
        qu'une des deux jambes soit liquidée si le prix bouge vite, car leurs marges sont séparées.
      </Note>
    </section>
  );
}

/** Funding extrême sans couverture : ce qu'on encaisse, et le mouvement qui l'annule. */
export function CarryDetail({ market }: { market: Market }) {
  const [size, setSize] = useState(10_000);
  if (market.funding === null || market.funding === 0) return null;
  const day = Math.abs(market.funding) * 24;
  const side = market.funding > 0 ? "vendeurs (shorts)" : "acheteurs (longs)";
  const fee = 2 * FEES.taker.HlPerp * (market.kind === "hip3" ? 2 : 1);
  return (
    <section className="space-y-3 text-xs text-gray-400">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-medium text-gray-300">Ce que rapporte ce funding</h3>
        <SizePicker value={size} onChange={setSize} label="Position" />
      </div>
      <div className="grid gap-x-8 gap-y-1 md:grid-cols-2">
        <Fact label="Encaissé par">{side}</Fact>
        <Fact label="Taux annualisé">{fmtApr(Math.abs(fundingApr(market.funding)))}</Fact>
        <Fact label="Par jour, au taux actuel">{fmtUsd(day * size)}</Fact>
        <Fact label="Frais d'aller-retour, au marché">{fmtUsd(fee * size)}</Fact>
      </div>
      <Note>
        Sans couverture, un mouvement défavorable de {(day * 100).toFixed(2)}&nbsp;% du prix efface une journée de funding. Le taux est refixé chaque heure et peut changer de signe : le graphique
        ci-dessous montre les 7 derniers jours.
      </Note>
    </section>
  );
}
