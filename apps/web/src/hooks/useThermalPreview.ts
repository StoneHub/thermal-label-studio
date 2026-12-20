import { useEffect, useState } from "react";
import type { LabelDocument } from "@tls/core";
import { renderThermalPreview, type ThermalPreview } from "../lib/printPreparation";

export interface ThermalPreviewState {
  /** The one-bit dots for `document`, or null while they are being prepared. */
  readonly preview: ThermalPreview | null;
  /** Share of the print zone that prints black, 0 to 1. */
  readonly ink: number | null;
}

const SETTLE_MS = 120;

/** Keep the exact printed dots for a LabelDocument revision ready for preview. */
export function useThermalPreview(document: LabelDocument): ThermalPreviewState {
  const [ready, setReady] = useState<{ document: LabelDocument; preview: ThermalPreview } | null>(null);
  useEffect(() => {
    if (document.elements.length === 0) { setReady(null); return; }
    let active = true;
    const timer = window.setTimeout(() => {
      renderThermalPreview(document)
        .then(preview => { if (active) setReady({ document, preview }); })
        .catch(() => { if (active) setReady(null); });
    }, SETTLE_MS);
    return () => { active = false; window.clearTimeout(timer); };
  }, [document]);
  const preview = ready?.document === document ? ready.preview : null;
  return { preview, ink: preview ? preview.blackPixelCount / (preview.width * preview.height) : null };
}
