import { useEffect, useRef } from "react";
import { ColorType, createChart, TickMarkType, type IChartApi, type ISeriesApi, type Time, type UTCTimestamp } from "lightweight-charts";

interface Props {
  points: { t: number; v: number }[];
  height?: number;
  /** Couleur selon le signe de la dernière valeur (PnL) ou fixe. */
  tone?: "auto" | "blue";
  /** Montants en dollars par défaut. À déclarer hors du composant : référence stable. */
  format?: (v: number) => string;
  /** Échelle fixe (une part va de 0 à 100). À déclarer hors du composant, comme `format`. */
  range?: { min: number; max: number };
  /** Date (ms) du point sous le curseur ou le doigt. Le graphique ne défile alors plus. */
  onPick?: (t: number) => void;
  /** Point à garder marqué une fois le curseur parti. */
  picked?: number | null;
}

/** Heure locale : par défaut, la bibliothèque affiche tout en UTC. */
const local = (time: Time, o: Intl.DateTimeFormatOptions) => new Date((time as number) * 1000).toLocaleString("fr-FR", o);
const HOUR_MIN = { hour: "2-digit", minute: "2-digit" } as const;
const DAY = { day: "numeric", month: "short" } as const;

export function AreaChart({ points, height = 220, tone = "blue", format = compact, range, onPick, picked = null }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  const chartRef = useRef<{ chart: IChartApi; series: ISeriesApi<"Area"> } | null>(null);
  // Par référence : une nouvelle fonction ne doit pas recréer le graphique.
  const pick = useRef(onPick);
  pick.current = onPick;
  const pickable = onPick !== undefined;

  useEffect(() => {
    const el = ref.current;
    if (!el || points.length === 0) return;
    const last = points[points.length - 1].v;
    const color = tone === "auto" ? (last >= 0 ? "#22c55e" : "#ef4444") : "#3b82f6";

    const chart = createChart(el, {
      layout: { background: { type: ColorType.Solid, color: "#111722" }, textColor: "#9ca3af" },
      grid: { vertLines: { color: "#1a2230" }, horzLines: { color: "#1a2230" } },
      rightPriceScale: { borderColor: "#1f2937", ...(range ? { scaleMargins: { top: 0.12, bottom: 0.05 } } : {}) },
      timeScale: {
        borderColor: "#1f2937",
        timeVisible: true,
        secondsVisible: false,
        tickMarkFormatter: (time: Time, type: TickMarkType) => local(time, type >= TickMarkType.Time ? HOUR_MIN : DAY),
      },
      localization: { timeFormatter: (time: Time) => local(time, { ...DAY, ...HOUR_MIN }) },
      ...(pickable ? { handleScroll: false, handleScale: false } : {}),
      width: el.clientWidth,
      height,
    });
    const series = chart.addAreaSeries({
      lineColor: color,
      topColor: `${color}55`,
      bottomColor: `${color}05`,
      lineWidth: 2,
      priceFormat: { type: "custom", formatter: format },
      ...(range ? { autoscaleInfoProvider: () => ({ priceRange: { minValue: range.min, maxValue: range.max } }) } : {}),
    });
    // lightweight-charts exige des temps strictement croissants et uniques.
    const seen = new Set<number>();
    const data = points
      .map((p) => ({ time: Math.floor(p.t / 1000) as UTCTimestamp, value: p.v }))
      .filter((p) => (seen.has(p.time) ? false : (seen.add(p.time), true)))
      .sort((a, b) => a.time - b.time);
    series.setData(data);
    chart.timeScale().fitContent();
    chartRef.current = { chart, series };

    // Événements « pointer » : la souris et le doigt se traitent pareil, sans
    // l'appui long que la bibliothèque exige sur écran tactile.
    const onPointer = (e: PointerEvent) => {
      const x = e.clientX - el.getBoundingClientRect().left;
      const scale = chart.timeScale();
      if (x > scale.width()) return;
      const first = scale.timeToCoordinate(data[0].time);
      const time = scale.coordinateToTime(x) ?? (first !== null && x < first ? data[0].time : data[data.length - 1].time);
      pick.current?.((time as number) * 1000);
    };
    if (pickable) {
      el.addEventListener("pointerdown", onPointer);
      el.addEventListener("pointermove", onPointer);
    }

    const ro = new ResizeObserver(() => chart.applyOptions({ width: el.clientWidth }));
    ro.observe(el);
    return () => {
      ro.disconnect();
      el.removeEventListener("pointerdown", onPointer);
      el.removeEventListener("pointermove", onPointer);
      chartRef.current = null;
      chart.remove();
    };
  }, [points, height, tone, format, range, pickable]);

  useEffect(() => {
    const at = picked === null ? null : (Math.floor(picked / 1000) as UTCTimestamp);
    chartRef.current?.series.setMarkers(at === null ? [] : [{ time: at, position: "inBar", shape: "circle", color: "#f9fafb", size: 1 }]);
  }, [picked, points, height, tone, format, range, pickable]);

  if (points.length === 0) {
    return (
      <div style={{ height }} className="flex items-center justify-center text-sm text-gray-500">
        Pas d'historique sur cette période.
      </div>
    );
  }
  // `pan-y` : glisser à l'horizontale choisit un point, à la verticale fait défiler la page.
  return <div ref={ref} className={`w-full ${pickable ? "cursor-crosshair touch-pan-y" : ""}`} />;
}

function compact(v: number): string {
  const a = Math.abs(v);
  const s = v < 0 ? "-" : "";
  if (a >= 1e9) return `${s}$${(a / 1e9).toFixed(2)}B`;
  if (a >= 1e6) return `${s}$${(a / 1e6).toFixed(2)}M`;
  if (a >= 1e3) return `${s}$${(a / 1e3).toFixed(1)}K`;
  return `${s}$${a.toFixed(0)}`;
}
