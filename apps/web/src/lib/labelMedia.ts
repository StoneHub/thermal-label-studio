/**
 * The print zone of the fixed PrinterProfile (Phomemo PM-241-BT, 4 × 6 stock):
 * the print node sends `SIZE 100 mm,150 mm` and the head prints 8 dots per
 * millimetre, so one LabelDocument unit is one printed dot.
 */
export const DOTS_PER_MM = 8;
export const LABEL_DOTS_PER_INCH = DOTS_PER_MM * 25.4;
/** Nominal resolution, as printed on the box. */
export const LABEL_NOMINAL_DPI = 203;
/** A 3 mm guide inside each edge. Label stock and feed drift make the outermost dots unreliable. */
export const SAFE_MARGIN_DOTS = 3 * DOTS_PER_MM;

export interface DotSize { readonly width: number; readonly height: number }
export interface DotRect { readonly x: number; readonly y: number; readonly width: number; readonly height: number }

export const dotsToInches = (dots: number): number => dots / LABEL_DOTS_PER_INCH;
export const dotsToMm = (dots: number): number => dots / DOTS_PER_MM;

const trim = (value: number, digits: number): string => String(Number(value.toFixed(digits)));

export const formatInches = (dots: number, digits = 2): string => dotsToInches(dots).toFixed(digits);
export const formatMm = (dots: number): string => trim(dotsToMm(dots), 1);

/** "100 × 150 mm", "3.94 × 5.91 in" and "800 × 1200 dots" for a print zone. */
export function describeMedia(size: DotSize) {
  return {
    mm: `${formatMm(size.width)} × ${formatMm(size.height)} mm`,
    inches: `${formatInches(size.width)} × ${formatInches(size.height)} in`,
    dots: `${size.width} × ${size.height} dots`,
    dpi: `${LABEL_NOMINAL_DPI} dpi`,
  };
}

/** The area inside the safe margin. */
export function safeZone(size: DotSize, margin = SAFE_MARGIN_DOTS): DotRect {
  const inset = Math.max(0, Math.min(margin, size.width / 2, size.height / 2));
  return { x: inset, y: inset, width: size.width - inset * 2, height: size.height - inset * 2 };
}

/** True when a box (already turned to how it sits on the label) stays inside the safe zone. */
export function insideSafeZone(box: DotRect, size: DotSize, margin = SAFE_MARGIN_DOTS): boolean {
  const zone = safeZone(size, margin);
  return box.x >= zone.x && box.y >= zone.y
    && box.x + box.width <= zone.x + zone.width && box.y + box.height <= zone.y + zone.height;
}

export type RulerTickKind = "inch" | "half" | "quarter" | "eighth";
export interface RulerTick {
  /** Distance from the zero edge, in dots. */
  readonly position: number;
  readonly kind: RulerTickKind;
  /** Whole-inch ticks carry their number. */
  readonly label?: string;
}

/** Eighth-inch ruler ticks along one edge of the print zone. */
export function rulerTicks(lengthDots: number): RulerTick[] {
  const ticks: RulerTick[] = [];
  const eighth = LABEL_DOTS_PER_INCH / 8;
  for (let index = 0; index * eighth <= lengthDots + 1e-6; index += 1) {
    const kind: RulerTickKind = index % 8 === 0 ? "inch" : index % 4 === 0 ? "half" : index % 2 === 0 ? "quarter" : "eighth";
    ticks.push({ position: index * eighth, kind, ...(kind === "inch" ? { label: String(index / 8) } : {}) });
  }
  return ticks;
}
