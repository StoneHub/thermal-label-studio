import React from "react";
import { describeMedia, type DotSize } from "../lib/labelMedia";
import type { CanvasView, CanvasZoom } from "./LabelCanvas";

interface Props {
  size: DotSize;
  /** Screen pixels per printed dot. */
  pixelsPerDot: number;
  view: CanvasView;
  zoom: CanvasZoom;
  guides: boolean;
  onView(view: CanvasView): void;
  onZoom(zoom: CanvasZoom): void;
  onGuides(guides: boolean): void;
}

/** CSS pixels across one printed dot at actual size (8 dots per millimetre, 96 px per inch). */
const ACTUAL_PIXELS_PER_DOT = 96 / 25.4 / 8;

function Segmented<T extends string>({ label, value, options, onChange }: {
  label: string; value: T; options: Array<{ value: T; label: string; title?: string }>; onChange(value: T): void;
}) {
  return <div className="segmented" role="group" aria-label={label}>{options.map(option => <button key={option.value} type="button"
    aria-pressed={value === option.value} title={option.title} onClick={() => onChange(option.value)}>{option.label}</button>)}</div>;
}

/** The print zone's size and how the canvas shows it. */
export function CanvasBar({ size, pixelsPerDot, view, zoom, guides, onView, onZoom, onGuides }: Props) {
  const media = describeMedia(size);
  return <div className="canvas-bar">
    <p className="media-readout" aria-label="Print zone">
      <span>{media.mm}</span><span className="is-wide-only">{media.inches}</span><span className="is-wide-only">{media.dots}</span><span>{media.dpi}</span>
    </p>
    <div className="canvas-bar-controls">
      <output className="zoom-readout is-wide-only" aria-label="Zoom level">{Math.round(pixelsPerDot / ACTUAL_PIXELS_PER_DOT * 100)}%</output>
      <Segmented label="Preview" value={view} onChange={onView} options={[
        { value: "thermal", label: "Thermal", title: "The exact one-bit dots that print" },
        { value: "design", label: "Design", title: "Artwork before thresholding" }]} />
      <Segmented label="Zoom" value={zoom} onChange={onZoom} options={[
        { value: "fit", label: "Fit" }, { value: "actual", label: "1:1", title: "Actual size" }]} />
      <button className="toggle" type="button" aria-pressed={guides} onClick={() => onGuides(!guides)} title="Safe margin, 3 mm">Guides</button>
    </div>
  </div>;
}
