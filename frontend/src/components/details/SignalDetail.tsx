import { basis, netVerdict, triggerText, verdict, type AlertRule, type HorizonKey, type HorizonStats, type TrackGroup } from "../../signals";
import { colorPct } from "../../format";
import { Block, Fact, IntervalBar, Note } from "../Detail";

const ORDER: HorizonKey[] = ["1h", "4h", "24h"];
const pct = (v: number | null | undefined, digits = 2) => (v == null ? "—" : `${v >= 0 ? "+" : "−"}${Math.abs(v * 100).toFixed(digits)}\u00a0%`);

export function SignalDetail({ g, h, rules }: { g: TrackGroup; h: HorizonKey; rules: Record<string, AlertRule> | undefined }) {
  const benchmark = g.benchmark === undefined ? "BTC" : g.benchmark;
  const rows = ORDER.map((k) => ({ k, s: g.horizons[k] as HorizonStats | undefined })).flatMap(({ k, s }) => {
    const b = s && basis(s);
    return b && s ? [{ k, s, b, v: verdict(s, g.coins, benchmark) }] : [];
  });
  const max = Math.max(0.001, ...rows.flatMap(({ b }) => [Math.abs(b.mean), ...(b.ci ?? []).map(Math.abs)]));
  const cur = g.horizons[h];
  const months = cur?.months ?? [];
  const top = Math.max(0.001, ...months.map((m) => Math.abs(m[2])));
  const net = cur?.net;
  const nv = netVerdict(cur, g.coins, benchmark);
  const trigger = triggerText(g.criterion, g.sign, rules);

  return (
    <>
      {trigger && (
        <p className="max-w-4xl leading-relaxed">
          <span className="text-gray-300">Ce qui le déclenche.</span> {trigger}
        </p>
      )}
      <div className="grid gap-4 lg:grid-cols-2">
        <Block title="Après l'alerte, écart moyen et intervalle à 95 %">
          <table className="w-full tabular-nums">
            <tbody>
              {rows.map(({ k, s, b, v }) => (
                <tr key={k} className={k === h ? "text-gray-200" : ""}>
                  <td className="w-9 py-1 text-gray-500">+{k}</td>
                  <td className={`w-16 text-right font-semibold ${colorPct(b.mean)}`}>{pct(b.mean)}</td>
                  <td className="px-3">{b.ci && <IntervalBar lo={b.ci[0]} hi={b.ci[1]} mean={b.mean} max={max} />}</td>
                  <td className="whitespace-nowrap text-right text-gray-500">
                    {b.n} ép. / {b.days} j
                  </td>
                  <td className="w-4 pl-2" title={v.text}>
                    {v.significant && <span className={b.mean > 0 ? "text-green-400" : "text-red-400"}>●</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="text-[11px] text-gray-600">
            À 4 h et 24 h : face {benchmark ? "aux autres cryptos" : "aux autres marchés HIP-3"}. À 1 h : {benchmark ? "face au BTC" : "rendement brut"}. ● : écart établi.
          </p>
        </Block>
        <Block title={`Ce qu'il en reste après coûts, à +${h}`}>
          {net ? (
            <>
              <Fact label={`${net.side > 0 ? "Acheter" : "Vendre"} à l'alerte${benchmark ? `, ${net.side > 0 ? "vendre" : "acheter"} autant de ${benchmark}` : ", sans couverture"}`} tone={colorPct(net.price)}>
                {pct(net.price)}
              </Fact>
              <Fact label={net.funding >= 0 ? "Funding encaissé" : "Funding payé"} tone={colorPct(net.funding)}>
                {pct(net.funding)}
              </Fact>
              <Fact label={`Frais, ${benchmark ? "4" : "2"} ordres au marché`} tone={colorPct(net.fees)}>
                {pct(net.fees)}
              </Fact>
              <Fact label="Glissement, aller-retour" tone={colorPct(net.slip)}>
                {pct(net.slip)}
              </Fact>
              <div className="border-t border-bg-border pt-1">
                <Fact label="Net moyen par trade" tone={colorPct(net.mean)}>
                  {pct(net.mean)}
                </Fact>
                {net.ci && (
                  <Fact label="Intervalle à 95 %">
                    {pct(net.ci[0])} à {pct(net.ci[1])}
                  </Fact>
                )}
                <Fact label="Trade médian" tone={colorPct(net.median)}>
                  {pct(net.median)}
                </Fact>
                <Fact label="Trades gagnants">{Math.round(net.win * 100)}&nbsp;%</Fact>
              </div>
              <p className={`text-[11px] ${nv.tone === "positive" ? "text-green-400" : nv.tone === "negative" ? "text-red-400" : "text-gray-500"}`}>
                {nv.text.split(/,| :|\./)[0]}
                {nv.tone === "neutral" && " : l'intervalle contient zéro ou le trade médian perd"}.
              </p>
              {net.live < 0.5 && (
                <p className="text-[11px] text-gray-600">Glissement habituel du marché pour {Math.round((1 - net.live) * 100)}&nbsp;% des trades : juste après un choc, il est plus élevé.</p>
              )}
            </>
          ) : (
            <p className="text-gray-500">{nv.text}.</p>
          )}
        </Block>
        {months.length > 0 && (
          <Block title={`Mois par mois, à +${h}`}>
            <table className="w-full tabular-nums">
              <tbody>
                {months.map(([m, n, x]) => (
                  <tr key={m}>
                    <td className="w-20 py-0.5 text-gray-500">{new Date(`${m}-15T00:00:00Z`).toLocaleDateString("fr-FR", { month: "short", year: "numeric" })}</td>
                    <td className="px-2">
                      <div className="flex h-2">
                        <div className="flex w-1/2 justify-end">{x < 0 && <div className="h-full rounded-l bg-red-500/60" style={{ width: `${(-x / top) * 100}%` }} />}</div>
                        <div className="w-1/2 border-l border-gray-600">{x > 0 && <div className="h-full rounded-r bg-green-500/60" style={{ width: `${(x / top) * 100}%` }} />}</div>
                      </div>
                    </td>
                    <td className={`w-16 text-right ${colorPct(x)}`}>{pct(x)}</td>
                    <td className="w-16 text-right text-gray-600">{n} ép.</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Block>
        )}
      </div>
      {cur?.spread && (
        <Note>
          <span className="text-gray-300">Dispersion à +{h}.</span> La moitié des épisodes finit entre {pct(cur.spread[1], 1)} et {pct(cur.spread[2], 1)}, et 9 sur 10 entre{" "}
          {pct(cur.spread[0], 1)} et {pct(cur.spread[3], 1)}. L'écart moyen est petit face à cette dispersion : il ne dit rien d'une alerte prise seule.
        </Note>
      )}
    </>
  );
}
