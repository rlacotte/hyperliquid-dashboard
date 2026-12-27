import type { ReactNode } from "react";

/**
 * Panneau de détail d'un indicateur, sous la barre du haut. Hauteur bornée : sur
 * téléphone, il défile sur lui-même et laisse la page visible dessous.
 */
export function DetailsPanel({ title, onClose, children, boxed }: {
  title: ReactNode;
  onClose: () => void;
  children: ReactNode;
  /** Dans une page plutôt que sous la barre : encadré, et sans hauteur bornée. */
  boxed?: boolean;
}) {
  return (
    <section
      data-panel="indicateur"
      className={`shrink-0 border-bg-border bg-bg-panel px-3 pb-3 text-xs text-gray-400 md:px-4 ${
        boxed ? "rounded-lg border" : "max-h-[60dvh] overflow-y-auto border-b"
      }`}
    >
      <div className="sticky top-0 z-10 mb-1 flex items-start justify-between gap-3 bg-bg-panel py-2">
        <h2 className="text-sm font-semibold text-gray-200">{title}</h2>
        <button type="button" onClick={onClose} aria-label="Fermer" className="px-1 text-gray-500 hover:text-gray-200">
          ✕
        </button>
      </div>
      {children}
    </section>
  );
}
