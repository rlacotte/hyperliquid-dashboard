import { useState } from "react";
import { usePolling } from "../hooks/usePolling";
import { api } from "../api";
import { Sparkline } from "./Sparkline";
import { fearGreedBgColor, fearGreedColor, fmtPct, fmtUsd, fmtUsdLarge } from "../format";
import { isStale, pct0, riskLevel, RISK_LEVELS } from "../moveRisk";
import type { IndicatorKey } from "../indicators";
import { IndicatorDetails } from "./IndicatorDetails";
import { MoveRiskDetails } from "./MoveRiskDetails";

interface MetricCardProps {
  icon: string;
  label: string;
  children: React.ReactNode;
  sparklineValues?: number[];
  sparklineColor?: string;
  /** Carte cliquable : ouvre un panneau de détail. */
  onClick?: () => void;
  active?: boolean;
}

function MetricCard({ icon, label, children, sparklineValues, sparklineColor, onClick, active }: MetricCardProps) {
  const Tag = onClick ? "button" : "div";
  return (
    <Tag
      {...(onClick ? { type: "button" as const, onClick, "aria-expanded": active } : {})}
      className={`flex min-w-[124px] flex-1 flex-col gap-1 rounded-lg border bg-bg-panel p-2 text-left sm:min-w-[140px] sm:p-3 ${
        active ? "border-gray-500" : "border-bg-border"
      } ${onClick ? "cursor-pointer hover:border-gray-600" : ""}`}
    >
      <div className="flex items-center gap-1.5 text-xs text-gray-500">
        <span>{icon}</span>
        <span className="truncate">{label}</span>
      </div>
      <div className="flex items-end justify-between gap-2">
        <div className="min-w-0 flex-1">{children}</div>
        {/* Téléphone : la carte est trop étroite pour la courbe et le libellé. */}
        {sparklineValues && sparklineValues.length >= 2 && (
          <span className="hidden sm:block">
            <Sparkline values={sparklineValues} color={sparklineColor} width={60} height={20} />
          </span>
        )}
      </div>
    </Tag>
  );
}

function Delta({ value, prev, suffix = "" }: { value: number; prev: number | null | undefined; suffix?: string }) {
  if (prev === null || prev === undefined || prev === 0) return null;
  const delta = value - prev;
  const pct = (delta / prev) * 100;
  if (Math.abs(pct) < 0.01) return null;
  const color = delta >= 0 ? "text-green-400" : "text-red-400";
  const arrow = delta >= 0 ? "▲" : "▼";
  return (
    <span className={`text-[10px] ${color}`}>
      {arrow} {Math.abs(pct).toFixed(2)}%{suffix}
    </span>
  );
}

export function GlobalMetricsBar() {
  const { data, error } = usePolling(() => api.globalMetrics(), 30000);
  const [open, setOpen] = useState<IndicatorKey | "risk" | null>(null);
  /** Un seul panneau à la fois ; recliquer sur la tuile le referme. */
  const toggles = (key: IndicatorKey | "risk") => ({ onClick: () => setOpen((o) => (o === key ? null : key)), active: open === key });

  if (error && !data) {
    return (
      <div className="border-b border-bg-border bg-bg-panel px-4 py-2 text-xs text-red-400">
        Erreur métriques globales : {error}
      </div>
    );
  }

  if (!data) {
    return (
      <div className="no-scrollbar flex shrink-0 gap-2 overflow-x-auto border-b border-bg-border bg-bg-panel px-3 py-2 md:px-4">
        {Array.from({ length: 8 }).map((_, i) => (
          <div key={i} className="h-16 min-w-[140px] flex-1 animate-pulse rounded-lg bg-bg-hover" />
        ))}
      </div>
    );
  }

  const fng = data.fear_greed;
  const cg = data.coingecko;
  const total = data.hl_advance_count + data.hl_decline_count;
  const advancePct = total > 0 ? (data.hl_advance_count / total) * 100 : 50;
  const risk = data.move_risk ?? null;
  const btc = risk?.assets.BTC;
  const level = btc ? RISK_LEVELS[riskLevel(btc.p_day, btc.base_day)] : null;

  return (
    <>
    <div className="no-scrollbar flex shrink-0 gap-2 overflow-x-auto border-b border-bg-border bg-bg-panel px-3 py-2 md:px-4">
      {/* Fear & Greed */}
      <MetricCard
        icon="😱"
        label="Fear & Greed"
        {...toggles("fear_greed")}
        sparklineValues={fng?.history.slice(-20)}
        sparklineColor={fng ? (fng.value <= 45 ? "#f97316" : fng.value >= 55 ? "#84cc16" : "#eab308") : "#6b7280"}
      >
        {fng ? (
          <div className="flex items-baseline gap-2">
            <span className={`text-xl font-bold ${fearGreedColor(fng.value)}`}>{fng.value}</span>
            <div>
              {/* Mini barre colorée 0-100 */}
              <div className="relative h-1.5 w-16 overflow-hidden rounded-full bg-gray-700">
                <div
                  className={`absolute h-full ${fearGreedBgColor(fng.value)}`}
                  style={{ width: `${fng.value}%` }}
                />
              </div>
              <div className="mt-0.5 text-[10px] text-gray-500">{fng.label}</div>
            </div>
          </div>
        ) : (
          <span className="text-sm text-gray-600">N/A</span>
        )}
      </MetricCard>

      {/* Risque de mouvement : probabilité d'une journée à ±5 % sur le BTC dans les 7 jours */}
      <MetricCard
        icon="🌪️"
        label="Risque 7 jours"
        {...(btc ? toggles("risk") : {})}
      >
        {btc && level && risk ? (
          <div>
            <div className="flex items-baseline gap-1.5 whitespace-nowrap">
              <span className={`text-lg font-semibold ${level.color}`}>{pct0(btc.p_day)}</span>
              <span className={`text-[11px] ${level.color}`}>{level.label}</span>
              {isStale(risk, Date.now()) && <span className="text-[10px] text-orange-400" title="Deribit ne répond plus">⚠</span>}
            </div>
            <div className="whitespace-nowrap text-[10px] text-gray-500">BTC : journée à ±5 % {open === "risk" ? "▴" : "▾"}</div>
          </div>
        ) : (
          <span className="text-sm text-gray-600">En calcul…</span>
        )}
      </MetricCard>

      {/* Total Marketcap */}
      <MetricCard
        icon="🌐"
        label="Marketcap"
        {...toggles("marketcap")}
        sparklineColor="#60a5fa"
        sparklineValues={undefined} // historique pas encore fetché ici, on utilise fng.history pattern
      >
        {cg ? (
          <div>
            <div className="text-lg font-semibold text-gray-200">
              {fmtUsdLarge(cg.total_marketcap_usd)}
            </div>
            <Delta
              value={cg.total_marketcap_usd}
              prev={cg.marketcap_change_24h_pct === null ? null : cg.total_marketcap_usd / (1 + cg.marketcap_change_24h_pct / 100)}
            />
          </div>
        ) : (
          <span className="text-sm text-gray-600">N/A</span>
        )}
      </MetricCard>

      {/* BTC Dominance */}
      <MetricCard icon="₿" label="BTC Dominance" {...toggles("dominance")} sparklineColor="#f59e0b">
        {cg ? (
          <div>
            <div className="text-lg font-semibold text-orange-400">
              {cg.btc_dominance.toFixed(1)}%
            </div>
            <div className="text-[10px] text-gray-500">ETH {cg.eth_dominance.toFixed(1)}%</div>
          </div>
        ) : (
          <span className="text-sm text-gray-600">N/A</span>
        )}
      </MetricCard>

      {/* OI totale Hyperliquid */}
      <MetricCard
        icon="📈"
        label="OI Totale HL"
        {...toggles("open_interest")}
        sparklineColor="#a78bfa"
        sparklineValues={undefined}
      >
        <div>
          <div className="text-lg font-semibold text-gray-200">
            {fmtUsdLarge(data.hl_open_interest_usd)}
          </div>
          <Delta value={data.hl_open_interest_usd} prev={data.prev?.hl_open_interest_usd} />
        </div>
      </MetricCard>

      {/* Volume 24h Hyperliquid */}
      <MetricCard
        icon="📊"
        label="Volume 24h HL"
        {...toggles("volume")}
        sparklineColor="#34d399"
        sparklineValues={undefined}
      >
        <div>
          <div className="text-lg font-semibold text-gray-200">
            {fmtUsdLarge(data.hl_volume_24h_usd)}
          </div>
          <Delta value={data.hl_volume_24h_usd} prev={data.prev?.hl_volume_24h_usd} />
        </div>
      </MetricCard>

      {/* Funding moyen */}
      <MetricCard icon="💸" label="Funding moy." {...toggles("funding")} sparklineColor="#f472b6">
        <div>
          <div
            className={`text-lg font-semibold font-mono ${
              data.hl_avg_funding >= 0 ? "text-green-400" : "text-red-400"
            }`}
          >
            {(data.hl_avg_funding * 100).toFixed(4)}%
          </div>
          <div className="text-[10px] text-gray-500">
            {data.hl_avg_funding >= 0 ? "longs paient" : "shorts paient"}
          </div>
        </div>
      </MetricCard>

      {/* Advance/Decline */}
      <MetricCard icon="⚖️" label="A/D 24h" {...toggles("breadth")}>
        <div>
          <div className="flex items-baseline gap-1.5">
            <span className="text-sm font-semibold text-green-400">{data.hl_advance_count}</span>
            <span className="text-[10px] text-gray-600">/</span>
            <span className="text-sm font-semibold text-red-400">{data.hl_decline_count}</span>
          </div>
          {/* Barre proportionnelle */}
          <div className="mt-1 flex h-1.5 w-full overflow-hidden rounded-full bg-red-500/30">
            <div className="h-full bg-green-500" style={{ width: `${advancePct}%` }} />
          </div>
          <div className="mt-0.5 text-[10px] text-gray-500">
            {advancePct.toFixed(0)}% haussiers
          </div>
        </div>
      </MetricCard>
    </div>
    {open === "risk"
      ? risk && <MoveRiskDetails risk={risk} onClose={() => setOpen(null)} />
      : open && <IndicatorDetails key={open} id={open} data={data} onClose={() => setOpen(null)} />}
    </>
  );
}
