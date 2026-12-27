import { colorPct, fmtPct, fmtUsdLarge } from "../../format";
import { fmtMultiple, holdersShare, revenueTrend, type RevenueRow } from "../../revenue";
import { FACTOR_LABELS, WEIGHTS, type Scored } from "../../selection";
import { Block, Fact, Note } from "../Detail";

const fmtScore = (v: number) => (Math.abs(v) < 0.005 ? "0.00" : `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(2)}`);

export function RevenueDetail({ row, scored, excluded, mcap, fdv }: { row: RevenueRow; scored: Scored | undefined; excluded: string | null; mcap: number | null; fdv: number | null }) {
  const annual = (row.rev_30d * 365) / 30;
  const share = holdersShare(row);
  const trend = revenueTrend(row);
  const sources = [...row.sources].sort((a, b) => b.rev_30d - a.rev_30d);
  const total = sources.reduce((s, x) => s + x.rev_30d, 0);
  return (
    <section className="space-y-4 text-xs text-gray-400">
      <div className="grid gap-4 md:grid-cols-2">
        <Block title="Revenus">
          <Fact label="Dernières 24 h">{fmtUsdLarge(row.rev_24h)}</Fact>
          <Fact label="30 derniers jours">
            {fmtUsdLarge(row.rev_30d)} {trend !== null && <span className={`font-normal ${colorPct(trend)}`}>{fmtPct(trend)}</span>}
          </Fact>
          <Fact label="30 jours précédents">{fmtUsdLarge(row.rev_prev_30d)}</Fact>
          <Fact label="12 derniers mois">{fmtUsdLarge(row.rev_1y)}</Fact>
          <Fact label="Reversé aux détenteurs">{share === null ? "non publié" : `${Math.round(share * 100)} %`}</Fact>
        </Block>
        <Block title="Valorisation">
          <Fact label="Capitalisation">{mcap === null ? "—" : fmtUsdLarge(mcap)}</Fact>
          <Fact label="Totalement diluée (FDV)">{fdv === null ? "—" : fmtUsdLarge(fdv)}</Fact>
          <Fact label="Capitalisation / revenus annualisés">{fmtMultiple(mcap !== null && annual > 0 ? mcap / annual : null)}</Fact>
          <Fact label="Capitalisation / 12 derniers mois">{fmtMultiple(mcap !== null && row.rev_1y > 0 ? mcap / row.rev_1y : null)}</Fact>
          {scored && <Fact label={`Médiane ${scored.peerLabel}`}>{fmtMultiple(scored.peerMedian)}</Fact>}
        </Block>
      </div>

      {sources.length > 1 && total > 0 && (
        <Block title="D'où viennent les revenus, sur 30 jours">
          {sources.slice(0, 8).map((s) => (
            <Fact key={`${s.kind}${s.name}`} label={`${s.name}${s.kind === "chain" ? " (chaîne)" : s.category ? ` (${s.category})` : ""}`}>
              {fmtUsdLarge(s.rev_30d)} <span className="font-normal text-gray-500">{Math.round((s.rev_30d / total) * 100)}&nbsp;%</span>
            </Fact>
          ))}
        </Block>
      )}

      {scored ? (
        <Block title={<>Score du modèle : {fmtScore(scored.score)}</>}>
          <table className="w-full">
            <tbody>
              {scored.factors.map((f) => (
                <tr key={f.key} className="border-t border-bg-border/60 align-top">
                  <td className="py-1 pr-2">
                    <div className="text-gray-300">{f.text}</div>
                    <div className="text-[11px] text-gray-600">{FACTOR_LABELS[f.key]}</div>
                  </td>
                  <td className="whitespace-nowrap py-1 text-right tabular-nums text-gray-500">
                    {fmtScore(f.value)} × {Math.round(WEIGHTS[f.key] * 100)}&nbsp;%
                  </td>
                  <td className={`w-14 py-1 text-right font-semibold tabular-nums ${colorPct(f.contribution)}`}>{fmtScore(f.contribution)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <Note>Chaque critère va de −1 (défavorable) à +1 (favorable), puis compte selon son poids. Le modèle n'a pas été validé sur l'historique : ce n'est pas un conseil.</Note>
        </Block>
      ) : (
        excluded && <Note>Pas de score pour ce token : {excluded}.</Note>
      )}
    </section>
  );
}
