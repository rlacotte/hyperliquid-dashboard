import { useMemo, useState, type ReactNode } from "react";
import { api } from "../api";
import { usePolling } from "../hooks/usePolling";
import { netVerdict, signalLabel, verdict, MIN_CLUSTERS, MIN_COINS, MIN_DAYS, type AlertRule, type HorizonKey, type TrackGroup } from "../signals";
import { colorPct, fmtAgo } from "../format";
import { InfoTip } from "../components/InfoTip";
import { Chevron, DetailRow, rowToggle } from "../components/Detail";
import { SignalDetail } from "../components/details/SignalDetail";

const HORIZONS: HorizonKey[] = ["1h", "4h", "24h"];

const pct = (v: number | null | undefined, digits = 2) =>
  v === null || v === undefined ? "—" : `${v >= 0 ? "+" : ""}${(v * 100).toFixed(digits)} %`;
const share = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${Math.round(v * 100)} %`);

export function SignalsPage() {
  const track = usePolling(() => api.trackRecord(), 300_000);
  const [h, setH] = useState<HorizonKey>("4h");
  const [open, setOpen] = useState<string | null>(null);

  const groups = useMemo(
    () => [...(track.data?.groups ?? [])].sort((a, b) => (b.horizons[h]?.n ?? 0) - (a.horizons[h]?.n ?? 0)),
    [track.data, h]
  );

  return (
    <main className="flex min-h-0 flex-1 flex-col gap-4 overflow-auto p-3 md:p-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-lg font-semibold text-white">Track record des signaux</h1>
        <div className="flex rounded-lg border border-bg-border bg-bg-panel p-0.5 text-sm">
          {HORIZONS.map((k) => (
            <button key={k} onClick={() => setH(k)} className={`rounded-md px-3 py-1 ${h === k ? "bg-blue-600 text-white" : "text-gray-400 hover:text-white"}`}>
              +{k}
            </button>
          ))}
        </div>
        {track.data && (
          <span className="text-xs text-gray-500">
            {track.data.outcomes.toLocaleString("fr-FR")} alertes mesurées · {track.data.lookback_days} derniers jours
            {track.data.ts ? ` · calculé il y a ${fmtAgo(track.data.ts)}` : ""}
          </span>
        )}
      </div>

      <section className="max-w-5xl shrink-0 rounded-lg border border-bg-border bg-bg-panel p-4 text-xs leading-relaxed text-gray-400">
        <p className="mb-1.5 text-sm text-gray-200">Ce qu'il s'est réellement passé après chaque alerte émise par ce dashboard.</p>
        <ul className="list-disc space-y-1 pl-5">
          <li>
            <span className="text-gray-300">Sans regard vers le futur</span> : le prix de départ est l'ouverture de la première bougie de 15 min qui suit
            l'alerte — celui auquel on aurait pu agir en la recevant.
          </li>
          <li>
            <span className="text-gray-300">Relatif au BTC</span> : un jour où tout baisse, tous les signaux baissiers paraissent excellents. La colonne
            « vs réf. » retire donc le mouvement du BTC sur la même fenêtre.
          </li>
          <li>
            <span className="text-gray-300">Témoin (4 h et 24 h)</span> : chaque alerte est comparée à la moyenne des autres marchés au même moment —
            cryptos avec cryptos, HIP-3 avec HIP-3. C'est ce qui sépare l'effet du signal d'un mouvement général. À 1 h, la mesure ne se compare qu'au
            BTC et le signale.
          </li>
          <li>
            <span className="text-gray-300">Première alerte du jour</span> : si un coin déclenche plusieurs fois le même signal dans la journée (UTC), seule la
            première compte. C'est la seule qu'on pouvait suivre sans savoir que d'autres viendraient ; en faire la moyenne exagérait l'effet des hausses
            et des chutes brutales.
          </li>
          <li>
            <span className="text-gray-300">Prudence statistique</span> : l'incertitude est calculée par blocs de 3 jours, car les coins alertés ensemble bougent ensemble. Aucun verdict sous {MIN_CLUSTERS} épisodes, {MIN_DAYS} jours
            ou {MIN_COINS} coins distincts. ● : l'intervalle à 95 % exclut zéro et l'épisode médian va dans le même sens. Sur une cinquantaine de mesures,
            deux ou trois peuvent passer ce seuil par hasard.
          </li>
          {Object.keys(track.data?.splits ?? {}).length > 0 && (
            <li>
              <span className="text-gray-300">Divisions d'actions écartées</span> ({Object.keys(track.data!.splits!).join(", ")}) : le cours change
              d'échelle d'un coup sans que personne ne gagne ni ne perde. Les alertes concernées ne sont pas mesurées.
            </li>
          )}
          <li>
            <span className="text-gray-300">Net des coûts</span> : ce qui reste d'un trade d'environ 6 000 $, ouvert au marché à la première alerte et fermé à
            l'horizon, une fois payés les frais au tarif de base, le funding et le glissement. Les cryptos sont couvertes par la position inverse sur le BTC,
            les marchés HIP-3 ne le sont pas. Le sens affiché est le meilleur des deux, choisi après coup : sans ●, un chiffre positif ne prouve rien. Le
            glissement est relevé au moment de l'alerte depuis le 27 décembre 2026 ; avant, c'est la valeur habituelle du marché, sans doute trop basse.
          </li>
          <li>Source : bougies Hyperliquid, indépendantes des interruptions passées de notre collecte. Rattrapage progressif de l'historique.</li>
        </ul>
      </section>

      {track.error && !track.data ? (
        <p className="text-sm text-gray-400">Track record indisponible pour l'instant.</p>
      ) : !track.data ? (
        <p className="text-sm text-gray-500">Chargement…</p>
      ) : groups.length === 0 ? (
        <p className="text-sm text-gray-400">Le rattrapage de l'historique vient de commencer : les premiers résultats apparaissent au fil des cycles.</p>
      ) : (
        // shrink-0 : sans lui, ce cadre défilant se réduit à 2 px sur téléphone, et le tableau disparaît.
        <div className="shrink-0 overflow-x-auto rounded-lg border border-bg-border">
          <table className="w-full text-sm">
            <thead className="bg-bg-panel text-xs text-gray-400">
              <tr>
                <Th align="left">Signal</Th>
                <Th secondary help="Première alerte du jour de chaque coin, puis nombre de jours distincts couverts.">Épisodes</Th>
                <Th secondary help="Part des épisodes où le prix a monté sur l'horizon.">Hausse</Th>
                <Th secondary help="Rendement moyen du coin après la première alerte du jour.">Moyen</Th>
                <Th secondary help="Plus robuste que la moyenne aux mouvements extrêmes.">Médian</Th>
                <Th secondary help="Crypto : rendement du coin moins celui du BTC sur la même fenêtre, en moyenne après la première alerte du jour. HIP-3 : rendement brut (pas de référence commune à des actions, de l'or et des devises).">vs réf.</Th>
                <Th secondary help="Crypto : part des épisodes où le coin a fait mieux que le BTC. HIP-3 : part des épisodes en hausse.">Bat la réf.</Th>
                <Th secondary help="Écart moyen aux autres marchés au même moment, après la première alerte du jour. C'est la base du verdict à 4 h et 24 h.">
                  vs autres marchés
                </Th>
                <Th help="Ce qui reste par trade après frais, funding et glissement, dans le meilleur des deux sens (choisi après coup). ● : résultat établi. Cliquez une ligne pour le détail.">
                  Net
                </Th>
                <Th align="left" last>
                  Verdict
                </Th>
              </tr>
            </thead>
            <tbody>
              {groups.map((g) => {
                const key = `${g.segment ?? "crypto"}|${g.criterion}|${g.sign}`;
                return <GroupRow key={key} g={g} h={h} rules={track.data?.rules} open={open === key} onToggle={() => setOpen((o) => (o === key ? null : key))} />;
              })}
            </tbody>
          </table>
        </div>
      )}
    </main>
  );
}

function GroupRow({ g, h, rules, open, onToggle }: { g: TrackGroup; h: HorizonKey; rules: Record<string, AlertRule> | undefined; open: boolean; onToggle: () => void }) {
  const s = g.horizons[h] ?? { n: 0 };
  const v = verdict(s, g.coins, g.benchmark === undefined ? "BTC" : g.benchmark);
  const net = netVerdict(s, g.coins, g.benchmark === undefined ? "BTC" : g.benchmark);
  const tone =
    v.tone === "positive" ? "text-green-400" : v.tone === "negative" ? "text-red-400" : v.tone === "neutral" ? "text-gray-300" : "text-gray-600";
  return (
    <>
    <tr onClick={rowToggle(onToggle)} className="cursor-pointer border-t border-bg-border hover:bg-bg-hover">
      <td className="px-3 py-2">
        <div className="font-medium text-gray-100">
          <Chevron open={open} label={signalLabel(g.criterion, g.sign)} />
          {signalLabel(g.criterion, g.sign)}
          {g.segment === "hip3" && (
            <span
              className="ml-1.5 rounded bg-purple-500/15 px-1 py-px align-middle text-[10px] font-medium text-purple-300"
              title="Actions, indices, matières premières, devises : mesuré en rendement brut, sans référence commune."
            >
              HIP-3
            </span>
          )}
        </div>
        <div className="text-[11px] text-gray-600">
          {g.alerts} alertes · {g.coins} {g.segment === "hip3" ? "marchés" : "coins"}
        </div>
      </td>
      <td className="hidden sm:table-cell whitespace-nowrap px-3 py-2 text-right tabular-nums text-gray-300">
        {s.n || "—"}
        {s.n_days !== undefined && s.n > 0 && <span className="text-[11px] text-gray-600"> / {s.n_days} j</span>}
      </td>
      <td className="hidden sm:table-cell whitespace-nowrap px-3 py-2 text-right tabular-nums text-gray-300">{share(s.p_up)}</td>
      <td className={`hidden sm:table-cell whitespace-nowrap px-3 py-2 text-right tabular-nums ${s.mean === undefined ? "text-gray-600" : colorPct(s.mean)}`}>{pct(s.mean)}</td>
      <td className={`hidden sm:table-cell whitespace-nowrap px-3 py-2 text-right tabular-nums ${s.median === undefined ? "text-gray-600" : colorPct(s.median)}`}>{pct(s.median)}</td>
      <td className={`hidden sm:table-cell whitespace-nowrap px-3 py-2 text-right font-semibold tabular-nums ${s.mean_vs_btc == null ? "text-gray-600" : colorPct(s.mean_vs_btc)}`}>
        {pct(s.mean_vs_btc)}
      </td>
      <td className="hidden sm:table-cell whitespace-nowrap px-3 py-2 text-right tabular-nums text-gray-300">{share(s.p_beat_btc)}</td>
      <td
        className={`hidden sm:table-cell whitespace-nowrap px-3 py-2 text-right font-semibold tabular-nums ${s.diff === undefined ? "text-gray-600" : colorPct(s.diff)}`}
        title={s.diff_ci ? `Intervalle à 95 % : ${pct(s.diff_ci[0])} à ${pct(s.diff_ci[1])} · médiane ${pct(s.diff_median)} · ${s.matched_n} épisodes` : undefined}
      >
        {pct(s.diff)}
      </td>
      <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums" title={net.text}>
        {s.net ? (
          <>
            <div className={`font-semibold ${net.tone === "positive" ? "text-green-400" : net.tone === "negative" ? "text-red-400" : "text-gray-400"}`}>
              {net.significant && <span className="mr-1 text-[10px]">●</span>}
              {pct(s.net.mean)}
            </div>
            <div className="text-[11px] text-gray-600">{s.net.side > 0 ? "acheter" : "vendre"}</div>
          </>
        ) : (
          <span className="text-gray-600">{s.net_cover !== undefined ? `${Math.floor(s.net_cover * 100)} %…` : "—"}</span>
        )}
      </td>
      <td className={`px-3 py-2 text-xs ${tone}`}>
        {v.significant && <span className="mr-1">●</span>}
        {v.text}
      </td>
    </tr>
    {open && (
      <DetailRow colSpan={10}>
        <SignalDetail g={g} h={h} rules={rules} />
      </DetailRow>
    )}
    </>
  );
}

function Th({
  children,
  align = "right",
  help,
  last,
  secondary,
}: {
  children: ReactNode;
  align?: "left" | "right";
  help?: string;
  last?: boolean;
  /** Masquée sous 640 px : sur téléphone, signal / vs réf. / verdict. */
  secondary?: boolean;
}) {
  return (
    <th className={`whitespace-nowrap px-3 py-2 font-medium ${align === "left" ? "text-left" : "text-right"} ${secondary ? "hidden sm:table-cell" : ""}`}>
      {children}
      {help && <InfoTip text={help} align={last ? "right" : "center"} />}
    </th>
  );
}
