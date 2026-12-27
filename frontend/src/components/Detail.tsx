/** Briques communes aux panneaux de détail, pour que toutes les pages se lisent pareil. */
import { useEffect, type MouseEvent, type ReactNode } from "react";

/** Libellé à gauche, valeur à droite. */
export function Fact({ label, children, tone = "text-gray-200" }: { label: ReactNode; children: ReactNode; tone?: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <span className="text-gray-500">{label}</span>
      <span className={`whitespace-nowrap text-right font-semibold tabular-nums ${tone}`}>{children}</span>
    </div>
  );
}

export function Block({ title, children }: { title: ReactNode; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <h4 className="mb-1.5 text-[11px] font-medium uppercase tracking-wide text-gray-500">{title}</h4>
      <div className="space-y-1">{children}</div>
    </div>
  );
}

export const Note = ({ children }: { children: ReactNode }) => <p className="max-w-4xl leading-relaxed text-gray-500">{children}</p>;

/** Bouton d'ouverture d'une ligne : c'est lui que voient le clavier et les lecteurs d'écran. */
export function Chevron({ open, label }: { open: boolean; label: string }) {
  return (
    <button type="button" aria-expanded={open} aria-label={`${open ? "Masquer" : "Afficher"} le détail : ${label}`} className="mr-1 inline-block w-3 text-gray-600 hover:text-gray-300">
      {open ? "▾" : "▸"}
    </button>
  );
}

/** Un clic sur un lien ou un bouton de la ligne garde son propre effet. */
export function rowToggle(toggle: () => void) {
  return (e: MouseEvent) => {
    const hit = (e.target as HTMLElement).closest("a,button");
    if (hit && !hit.hasAttribute("aria-expanded")) return;
    toggle();
  };
}

/** Ligne de tableau dépliée. Le contenu reste à l'écran quand le tableau défile en largeur. */
export function DetailRow({ colSpan, children }: { colSpan: number; children: ReactNode }) {
  return (
    <tr data-detail>
      <td colSpan={colSpan} className="bg-bg-base p-0">
        <div className="sticky left-0 max-w-[calc(100vw-1.75rem)] space-y-3 whitespace-normal p-3 text-xs text-gray-400">{children}</div>
      </td>
    </tr>
  );
}

/** Intervalle [lo, hi] et moyenne sur une échelle symétrique autour de zéro. */
export function IntervalBar({ lo, hi, mean, max }: { lo: number; hi: number; mean: number; max: number }) {
  const x = (v: number) => 50 + (Math.max(-max, Math.min(max, v)) / max) * 50;
  const tone = lo > 0 ? "bg-green-500" : hi < 0 ? "bg-red-500" : "bg-gray-500";
  return (
    <div className="relative h-3 w-full min-w-[80px]" aria-hidden>
      <div className="absolute left-1/2 top-0 h-full w-px bg-gray-600" />
      <div className={`absolute top-1 h-1 rounded-full ${tone} opacity-60`} style={{ left: `${x(lo)}%`, width: `${Math.max(1, x(hi) - x(lo))}%` }} />
      <div className={`absolute top-0.5 h-2 w-2 -translate-x-1/2 rounded-full ${tone}`} style={{ left: `${x(mean)}%` }} />
    </div>
  );
}

/** Fenêtre de détail : plein écran sur téléphone, Échap ou clic à côté pour fermer. */
export function DetailDialog({ label, header, onClose, children }: { label: string; header: ReactNode; onClose: () => void; children: ReactNode }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 sm:p-4" onClick={onClose}>
      <div
        role="dialog"
        aria-label={`Détail ${label}`}
        className="flex h-full w-full max-w-4xl flex-col overflow-hidden border-bg-border bg-bg-panel sm:h-auto sm:max-h-[90vh] sm:rounded-xl sm:border"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="relative flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-bg-border p-4 pr-14">
          {header}
          <button onClick={onClose} aria-label="Fermer" className="absolute right-2 top-2.5 rounded-md px-3 py-1.5 text-lg text-gray-400 hover:bg-bg-hover hover:text-white">
            ✕
          </button>
        </div>
        <div className="flex-1 space-y-6 overflow-auto p-3 sm:p-4">{children}</div>
      </div>
    </div>
  );
}
