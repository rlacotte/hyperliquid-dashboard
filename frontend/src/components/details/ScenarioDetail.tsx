import { colorPct } from "../../format";
import { BETA_WEEKS, toLog, toPct, tokenParts, type Model, type Token, type TokenHistory } from "../../scenario";
import { Block, Fact, Note } from "../Detail";

const pc = (x: number) => `${x >= 0 ? "+" : "−"}${Math.abs(x * 100).toFixed(Math.abs(x) < 0.0995 ? 1 : 0)}\u00a0%`;

export function ScenarioDetail({ t, model, R, H, horizonLabel, history, error, steps }: {
  t: Token;
  model: Model;
  R: number;
  H: number;
  horizonLabel: string;
  history: TokenHistory | null;
  error: { p10: number; p90: number; tokens: number } | null;
  steps: number[];
}) {
  const parts = tokenParts(t, R, H);
  const btc = toPct(R);
  const range = error ? ([(1 + parts.total) * (1 + error.p10) - 1, (1 + parts.total) * (1 + error.p90) - 1] as const) : null;
  if (t.isBtc) return <Note>Le BTC est l'hypothèse de départ : sa performance est celle que vous choisissez avec le curseur.</Note>;
  return (
    <section className="space-y-4 text-xs text-gray-400">
      <div className="grid gap-4 md:grid-cols-2">
        <Block title={`Si le BTC fait ${pc(btc)} en ${horizonLabel}`}>
          <Fact label={`Suit le BTC (bêta ${t.betaAdj.toFixed(2)})`} tone={colorPct(parts.fromBtc)}>
            {pc(parts.fromBtc)}
          </Fact>
          <Fact label="Dérive propre, à BTC inchangé" tone={colorPct(parts.fromDrift)}>
            {pc(parts.fromDrift)}
          </Fact>
          <div className="border-t border-bg-border pt-1">
            <Fact label="Prévision médiane" tone={colorPct(parts.total)}>
              {pc(parts.total)}
            </Fact>
            {range && (
              <Fact label="8 fois sur 10, entre">
                {pc(range[0])} et {pc(range[1])}
              </Fact>
            )}
          </div>
        </Block>
        <Block title="Pour d'autres performances du BTC">
          {steps.map((s) => {
            const total = tokenParts(t, toLog(s / 100), H).total;
            return (
              <Fact key={s} label={`BTC ${s > 0 ? "+" : s < 0 ? "−" : ""}${Math.abs(s)}\u00a0%`} tone={colorPct(total)}>
                {pc(total)}
              </Fact>
            );
          })}
        </Block>
      </div>
      <Note>
        <span className="text-gray-300">Mesures.</span> Sur {BETA_WEEKS} semaines, le token bouge de {t.beta.toFixed(2)}&nbsp;% quand le BTC bouge de 1&nbsp;% ; sur tout son historique ({t.weeks} semaines), sa
        dérive est de {pc(toPct(t.drift * 52))} par an. Le modèle ramène ces deux chiffres vers la moyenne des tokens (bêta {model.meanBeta.toFixed(2)}), parce que les écarts passés ne se reproduisent
        qu'en partie.
      </Note>
      {history ? (
        <Note>
          <span className="text-gray-300">Passé de ce token.</span> Méthode rejouée sur {history.windows} périodes de {horizonLabel} qui se recouvrent, soit environ {history.independent} indépendante
          {history.independent > 1 ? "s" : ""}, en supposant le BTC connu. Le token a fini du côté prévu (hausse ou baisse) {Math.round(history.rightSide * 100)}&nbsp;% du temps, et son résultat médian a {history.medianError >= 0 ? "dépassé la" : "été en dessous de la"} prévision de{" "}
          {pc(Math.abs(history.medianError)).slice(1)}.{history.independent < 4 && " C'est trop peu de périodes pour en tirer une règle."}
        </Note>
      ) : (
        <Note>Trop peu d'historique pour rejouer la méthode sur ce token : elle n'a pas été vérifiée ici.</Note>
      )}
      {error && (
        <Note>
          <span className="text-gray-300">Fourchette.</span> Elle vient des erreurs passées de la méthode sur {error.tokens} tokens, en supposant le BTC connu. L'incertitude sur le BTC lui-même s'y ajoute.
        </Note>
      )}
    </section>
  );
}
