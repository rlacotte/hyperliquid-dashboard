import { fmtAgo } from "../format";
import { isStale, pct0, pct1, riskLevel, RISK_LEVELS, type MoveRisk, type MoveRiskAsset } from "../moveRisk";

function AssetRisk({ coin, a }: { coin: string; a: MoveRiskAsset }) {
  const day = RISK_LEVELS[riskLevel(a.p_day, a.base_day)];
  const touch = RISK_LEVELS[riskLevel(a.p_touch, a.base_touch)];
  return (
    <div className="rounded-lg border border-bg-border p-3">
      <div className="mb-2 flex items-baseline justify-between">
        <span className="font-semibold text-gray-200">{coin}</span>
        <span className={`text-xs font-semibold ${day.color}`}>{day.label}</span>
      </div>
      <table className="w-full tabular-nums">
        <thead>
          <tr className="text-[11px] text-gray-500">
            <th className="pb-1 text-left font-normal">Dans les 7 jours</th>
            <th className="pb-1 text-right font-normal">Maintenant</th>
            <th className="pb-1 text-right font-normal">D'habitude</th>
          </tr>
        </thead>
        <tbody className="text-gray-300">
          <tr>
            <td className="py-0.5">Au moins une journée à ±5 %</td>
            <td className={`text-right font-semibold ${day.color}`}>{pct0(a.p_day)}</td>
            <td className="text-right text-gray-500">{pct0(a.base_day)}</td>
          </tr>
          <tr>
            <td className="py-0.5">Le prix touche +10 % ou −10 %</td>
            <td className={`text-right font-semibold ${touch.color}`}>{pct0(a.p_touch)}</td>
            <td className="text-right text-gray-500">{pct0(a.base_touch)}</td>
          </tr>
        </tbody>
      </table>
      <p className="mt-2 leading-snug text-gray-500">
        Volatilité implicite {a.dvol.toFixed(0)}, plus haute que {pct0(a.dvol_pct_1y)} des jours de l'an dernier. Mouvement typique :{" "}
        <span className="whitespace-nowrap">±{pct1(a.sigma_day)}</span> par jour, <span className="whitespace-nowrap">±{pct1(a.sigma_week)}</span> par semaine.
      </p>
    </div>
  );
}

export function MoveRiskDetails({ risk, onClose }: { risk: MoveRisk; onClose: () => void }) {
  const btc = risk.assets.BTC;
  const stale = isStale(risk, Date.now());
  return (
    <section className="shrink-0 border-b border-bg-border bg-bg-panel px-3 py-3 text-xs text-gray-400 md:px-4">
      <div className="mb-2 flex items-start justify-between gap-3">
        <h2 className="text-sm font-semibold text-gray-200">Risque de mouvement violent dans les 7 jours</h2>
        <button onClick={onClose} aria-label="Fermer" className="px-1 text-gray-500 hover:text-gray-200">
          ✕
        </button>
      </div>
      <div className="grid gap-3 md:grid-cols-2">
        {(["BTC", "ETH"] as const).map((c) => {
          const a = risk.assets[c];
          return a ? <AssetRisk key={c} coin={c} a={a} /> : null;
        })}
      </div>
      <p className="mt-3 max-w-4xl leading-relaxed text-gray-500">
        Fréquences observées depuis avril 2021 les jours où la volatilité implicite des options (indice DVOL de Deribit) était proche de l'actuelle
        {btc ? ` (±${btc.bandwidth} points : ${btc.similar_days} jours pour le BTC)` : ""}. Testé jour après jour depuis 2023 avec le seul passé connu :
        20 % plus précis que la fréquence moyenne pour le BTC, mais surestime de quelques points quand le risque est élevé. Niveau : calme sous
        0,7 fois la fréquence habituelle, élevé à partir de 1,2 fois, très élevé à partir de 1,6 fois. Ne dit rien du sens du mouvement.{" "}
        <span className={stale ? "text-orange-400" : ""}>
          {stale ? `Deribit ne répond plus : estimation d'il y a ${fmtAgo(risk.ts)}.` : `Mis à jour il y a ${fmtAgo(risk.ts)}, toutes les 30 min.`}
        </span>
      </p>
    </section>
  );
}
