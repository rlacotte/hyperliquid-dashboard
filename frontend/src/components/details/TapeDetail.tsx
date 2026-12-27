import { colorPct, fmtPrice, fmtUsd, fmtUsdSigned } from "../../format";
import type { Market } from "../../hl/client";
import { href } from "../../router";
import type { Flow, Order, TakerSum } from "../../tape";
import { shortAddr } from "../../wallet";
import { Fact } from "../Detail";

const share = (part: number, total: number | null | undefined) => (total ? `${((part / total) * 100).toFixed(part / total < 0.001 ? 3 : 2)}\u00a0%` : "—");

const Wallet = ({ a }: { a: string }) => (
  <a href={href("wallet", a)} className="font-mono text-blue-300 hover:underline">
    {shortAddr(a)}
  </a>
);

const MAKERS = 12;

export function OrderDetail({ o, market }: { o: Order; market: Market | undefined }) {
  const makers = [...o.makers];
  return (
    <>
      <div className="grid gap-x-8 gap-y-1 sm:grid-cols-2 lg:grid-cols-3">
        <Fact label="Taille">
          {o.size.toLocaleString("fr-FR", { maximumFractionDigits: 4 })} {market?.name ?? o.coin}
        </Fact>
        <Fact label="Prix moyen">{fmtPrice(o.vwap)}</Fact>
        <Fact label="Exécutions">{o.fills}</Fact>
        <Fact label="Part du volume 24 h">{share(o.notional, market?.volume24h)}</Fact>
        <Fact label="Part de l'open interest">{share(o.notional, market?.openInterestUsd)}</Fact>
        <Fact label="Heure">{new Date(o.time).toLocaleTimeString("fr-FR")}</Fact>
      </div>
      <p className="leading-relaxed">
        <Wallet a={o.taker} /> a {o.side === "B" ? "acheté aux" : "vendu aux"} {makers.length > 1 ? `${makers.length} comptes suivants` : "compte suivant"} :{" "}
        {makers.slice(0, MAKERS).map((m, i) => (
          <span key={m}>
            {i > 0 && ", "}
            <Wallet a={m} />
          </span>
        ))}
        {makers.length > MAKERS && ` et ${makers.length - MAKERS} autres`}.
      </p>
      <p className="text-gray-500">Le flux ne dit pas si cet ordre ouvre ou ferme une position : la page du compte le montre.</p>
    </>
  );
}

export function FlowDetail({ f, takers, minUsd }: { f: Flow; takers: TakerSum[]; minUsd: number }) {
  return (
    <div className="mt-1.5 space-y-1 rounded-md bg-bg-base p-2 text-[11px] text-gray-400">
      <Fact label="Achats au marché" tone="text-green-400">
        {fmtUsd((f.gross + f.net) / 2)}
      </Fact>
      <Fact label="Ventes au marché" tone="text-red-400">
        {fmtUsd((f.gross - f.net) / 2)}
      </Fact>
      <Fact label="Transactions">{f.trades}</Fact>
      {takers.length > 0 ? (
        <>
          <p className="pt-1 text-gray-600">Principaux initiateurs, ordres d'au moins {fmtUsd(minUsd)}</p>
          {takers.map((t) => (
            <Fact key={t.taker} label={<Wallet a={t.taker} />} tone={colorPct(t.net)}>
              {fmtUsdSigned(t.net)}
            </Fact>
          ))}
        </>
      ) : (
        <p className="pt-1 text-gray-600">Aucun ordre d'au moins {fmtUsd(minUsd)} : beaucoup de petits.</p>
      )}
    </div>
  );
}
