import { colorPct, fmtPrice, fmtUsd, fmtUsdSigned } from "../../format";
import { exposureSplit, liquidatedBy, pnlAfter, type PositionView } from "../../wallet";
import { DetailsPanel } from "../DetailsPanel";
import { Block, Fact, Note } from "../Detail";

export type WalletStat = "total" | "margin" | "exposure" | "leverage" | "upnl" | "withdrawable";

export interface DexMargin {
  dex: string;
  value: number;
  used: number;
  withdrawable: number;
}

const TITLES: Record<WalletStat, string> = {
  total: "Valeur totale",
  margin: "Marge perp",
  exposure: "Exposition",
  leverage: "Levier effectif",
  upnl: "PnL latent",
  withdrawable: "Retirable",
};

const name = (p: PositionView) => (p.dex ? p.coin.slice(p.dex.length + 1) : p.coin);
const dexName = (d: string) => (d ? `HIP-3 ${d}` : "Cryptos");
const pct = (x: number) => `${(x * 100).toFixed(Math.abs(x) < 0.0995 ? 1 : 0)}\u00a0%`;

export function WalletStatDetail({ id, positions, dexs, total, onClose }: { id: WalletStat; positions: PositionView[]; dexs: DexMargin[]; total: number | null; onClose: () => void }) {
  const margin = dexs.reduce((s, d) => s + d.value, 0);
  const used = dexs.reduce((s, d) => s + d.used, 0);
  const split = exposureSplit(positions);
  const gross = split.long + split.short;
  const active = dexs.filter((d) => Math.abs(d.value) >= 0.01);

  const body = () => {
    switch (id) {
      case "total":
        return (
          <>
            <div className="max-w-md space-y-1">
              <Fact label="Marge perp">{fmtUsd(margin)}</Fact>
              {total !== null && <Fact label="Spot et autres (coffres, staking)">{fmtUsdSigned(total - margin)}</Fact>}
            </div>
            <Note>La valeur totale vient de l'historique d'Hyperliquid, relevé de temps en temps ; la marge est lue en direct. Un écart de quelques minutes entre les deux est normal.</Note>
          </>
        );
      case "margin":
      case "withdrawable":
        return (
          <>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {active.map((d) => (
                <Block key={d.dex} title={dexName(d.dex)}>
                  <Fact label="Valeur">{fmtUsd(d.value)}</Fact>
                  <Fact label="Engagée dans des positions">{fmtUsd(d.used)}</Fact>
                  <Fact label="Retirable">{fmtUsd(d.withdrawable)}</Fact>
                </Block>
              ))}
            </div>
            <Note>
              {id === "margin"
                ? "Chaque DEX a sa propre marge : une perte sur un marché HIP-3 ne prend pas dans la marge des cryptos. Le PnL latent est compris dans la valeur."
                : "Ce qui reste une fois couverte la marge exigée par les positions ouvertes. Le retirer rapproche les liquidations en marge croisée."}
            </Note>
          </>
        );
      case "exposure":
        return (
          <>
            <div className="grid gap-4 md:grid-cols-2">
              <Block title="Répartition">
                <Fact label="Achats" tone="text-green-400">
                  {fmtUsd(split.long)}
                </Fact>
                <Fact label="Ventes" tone="text-red-400">
                  {fmtUsd(split.short)}
                </Fact>
                <Fact label="Nette (achats moins ventes)">{fmtUsdSigned(split.net)}</Fact>
              </Block>
              <Block title="Plus grosses positions">
                {positions.slice(0, 5).map((p) => (
                  <Fact key={`${p.dex}${p.coin}`} label={`${name(p)} (${p.side === "long" ? "achat" : "vente"})`}>
                    {fmtUsd(p.notional)} <span className="font-normal text-gray-500">{gross > 0 ? pct(p.notional / gross) : ""}</span>
                  </Fact>
                ))}
              </Block>
            </div>
            <Note>L'exposition totale additionne achats et ventes. L'exposition nette dit ce que le compte gagne ou perd si tout le marché bouge du même côté.</Note>
          </>
        );
      case "leverage":
        return (
          <>
            <div className="max-w-md space-y-1">
              <Fact label="Exposition totale / marge">{margin > 0 ? `${(gross / margin).toFixed(2)}×` : "—"}</Fact>
              <Fact label="Exposition nette / marge">{margin > 0 ? `${(split.net / margin).toFixed(2)}×` : "—"}</Fact>
              <Fact label="Marge engagée">{margin > 0 ? pct(used / margin) : "—"}</Fact>
              {[-0.05, 0.05].map((m) => (
                <Fact key={m} label={`Si tout fait ${m > 0 ? "+" : "−"}5 %`} tone={colorPct(split.net * m)}>
                  {fmtUsdSigned(split.net * m)}
                  {margin > 0 && <span className="font-normal text-gray-500"> soit {pct((split.net * m) / margin)} de la marge</span>}
                </Fact>
              ))}
            </div>
            <Note>Le calcul suppose que tous les marchés bougent d'autant, ce qui n'arrive jamais exactement : achats et ventes peuvent perdre en même temps.</Note>
          </>
        );
      case "upnl": {
        const sorted = [...positions].sort((a, b) => b.upnl - a.upnl);
        const wins = sorted.filter((p) => p.upnl > 0).slice(0, 5);
        const losses = sorted.filter((p) => p.upnl < 0).reverse().slice(0, 5);
        const list = (items: PositionView[], none: string) =>
          items.length === 0 ? (
            <p className="text-gray-600">{none}</p>
          ) : (
            items.map((p) => (
              <Fact key={`${p.dex}${p.coin}`} label={name(p)} tone={colorPct(p.upnl)}>
                {fmtUsdSigned(p.upnl)}
              </Fact>
            ))
          );
        return (
          <>
            <div className="grid gap-4 md:grid-cols-2">
              <Block title="Plus gros gains">{list(wins, "Aucune position gagnante.")}</Block>
              <Block title="Plus grosses pertes">{list(losses, "Aucune position perdante.")}</Block>
            </div>
            <Note>Gain ou perte si tout était fermé au prix actuel, avant frais et glissement. Le funding déjà payé ou encaissé n'y est pas.</Note>
          </>
        );
      }
    }
  };
  return (
    <DetailsPanel boxed title={TITLES[id]} onClose={onClose}>
      <div className="space-y-3">{positions.length === 0 && ["exposure", "leverage", "upnl"].includes(id) ? <p>Aucune position ouverte.</p> : body()}</div>
    </DetailsPanel>
  );
}

const MOVES = [-0.1, -0.05, 0.05, 0.1];

export function PositionDetail({ p }: { p: PositionView }) {
  return (
    <>
      <div className="grid gap-4 md:grid-cols-2">
        <Block title="PnL si le prix bouge à partir de maintenant">
          {MOVES.map((m) => {
            const dead = liquidatedBy(p, m);
            const v = pnlAfter(p, m);
            return (
              <Fact key={m} label={`${m > 0 ? "+" : "−"}${Math.abs(m * 100)} %, soit ${fmtPrice(p.markPx * (1 + m))}`} tone={dead ? "text-red-400" : colorPct(v)}>
                {dead ? "liquidation" : fmtUsdSigned(v)}
              </Fact>
            );
          })}
        </Block>
        <Block title="Coût de la position">
          <Fact label="Taille">{p.size.toLocaleString("fr-FR", { maximumFractionDigits: 4 })}</Fact>
          <Fact label="Marge engagée">{fmtUsd(p.marginUsed)}</Fact>
          <Fact label="PnL latent" tone={colorPct(p.upnl)}>
            {fmtUsdSigned(p.upnl)}
          </Fact>
          <Fact label="Funding depuis l'ouverture" tone={colorPct(p.fundingSinceOpen)}>
            {fmtUsdSigned(p.fundingSinceOpen)}
          </Fact>
        </Block>
      </div>
      {p.leverageType === "cross" && <Note>Marge croisée : le reste du compte peut absorber une perte, donc la liquidation dépend aussi des autres positions.</Note>}
    </>
  );
}
