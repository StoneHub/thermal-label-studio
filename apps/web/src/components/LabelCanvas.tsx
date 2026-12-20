import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { LabelDocument, LabelImageElement } from "@tls/core";
import {
  constrainImageGeometry, resizeImageFromCorner, withElementGeometry,
  type ElementGeometry, type ResizeCorner,
} from "../lib/editorModel";
import { SAFE_MARGIN_DOTS } from "../lib/labelMedia";
import type { ThermalPreview } from "../lib/printPreparation";
import { renderForBrowser } from "../lib/textMeasure";
import { Icon } from "./icons";
import { Rulers } from "./Rulers";

export type CanvasView = "design" | "thermal";
export type CanvasZoom = "fit" | "actual";

const RESIZE_CORNERS: Array<{ corner: ResizeCorner; name: string; className: string }> = [
  { corner: { x: -1, y: -1 }, name: "top left", className: "top-left" },
  { corner: { x: 1, y: -1 }, name: "top right", className: "top-right" },
  { corner: { x: -1, y: 1 }, name: "bottom left", className: "bottom-left" },
  { corner: { x: 1, y: 1 }, name: "bottom right", className: "bottom-right" },
];

type Drag = { elementId: string; startX: number; startY: number; originX: number; originY: number; dx: number; dy: number };
type Resize = { element: LabelImageElement; corner: ResizeCorner; pointerId: number; geometry: ElementGeometry };

interface Props {
  /** The committed LabelDocument of the current page. */
  document: LabelDocument;
  /** The same document with any text or size draft from the inspector applied. */
  draft: LabelDocument;
  selectedId: string | null;
  view: CanvasView;
  zoom: CanvasZoom;
  guides: boolean;
  /** The printed dots for `document`, or null while they are being prepared. */
  thermal: ThermalPreview | null;
  cropping: boolean;
  locked: boolean;
  previousPage?: LabelDocument;
  nextPage?: LabelDocument;
  onPaper(node: HTMLDivElement | null): void;
  onSelect(elementId: string | null): void;
  onMove(elementId: string, x: number, y: number): void;
  onResize(elementId: string, geometry: ElementGeometry): void;
  onRotate(): void;
  onPage(delta: -1 | 1): void;
  onDropFiles(files: File[]): void;
  /** Printed dots per screen pixel changed (for the zoom readout). */
  onScale(cssPixelsPerDot: number): void;
}

/**
 * The print zone: the label drawn one document unit per printed dot, with
 * rulers, a safe-margin guide, direct drag and resize, and the exact
 * one-bit thermal preview laid over the editable drawing.
 */
export function LabelCanvas(props: Props) {
  const { document, draft, selectedId, view, zoom, guides, thermal, cropping, locked } = props;
  const paper = useRef<HTMLDivElement | null>(null);
  const dots = useRef<HTMLCanvasElement>(null);
  const [drag, setDrag] = useState<Drag | null>(null);
  const [resize, setResize] = useState<Resize | null>(null);
  const [dropTarget, setDropTarget] = useState(false);
  const [pixelsPerDot, setPixelsPerDot] = useState(1);
  const { onPaper, onScale } = props;

  const attachPaper = useCallback((node: HTMLDivElement | null) => { paper.current = node; onPaper(node); }, [onPaper]);
  useEffect(() => {
    const node = paper.current;
    if (!node) return;
    const measure = () => {
      const next = node.clientWidth / document.size.width;
      setPixelsPerDot(next);
      onScale(next);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [document.size.width, onScale]);
  // A gesture never outlives the page or revision it started on.
  useEffect(() => { setDrag(null); setResize(null); }, [document]);

  const shown = useMemo(() => {
    if (resize) return withElementGeometry(draft, resize.element.id, resize.geometry);
    if (drag && (drag.dx || drag.dy)) {
      const element = draft.elements.find(candidate => candidate.id === drag.elementId);
      const moved = { x: drag.originX + drag.dx, y: drag.originY + drag.dy };
      const position = element?.type === "image"
        ? constrainImageGeometry({ ...moved, width: element.width, height: element.height }, element.rotation ?? 0, draft.size)
        : moved;
      return withElementGeometry(draft, drag.elementId, { x: position.x, y: position.y });
    }
    return draft;
  }, [draft, drag, resize]);
  const markup = useMemo(() => renderForBrowser(shown).source, [shown]);
  const previousMarkup = useMemo(() => props.previousPage ? renderForBrowser(props.previousPage).source : null, [props.previousPage]);
  const nextMarkup = useMemo(() => props.nextPage ? renderForBrowser(props.nextPage).source : null, [props.nextPage]);
  const selected = shown.elements.find(element => element.id === selectedId);

  // The thermal preview shows committed dots only; a live gesture or draft shows the drawing underneath.
  const showDots = view === "thermal" && thermal !== null && shown === document && !cropping;
  useEffect(() => {
    const canvas = dots.current;
    if (!canvas || !thermal) return;
    canvas.width = thermal.width;
    canvas.height = thermal.height;
    canvas.getContext("2d")?.putImageData(new ImageData(new Uint8ClampedArray(thermal.pixels), thermal.width, thermal.height), 0, 0);
  }, [thermal]);

  const toDots = (clientX: number, clientY: number) => {
    const rect = paper.current?.getBoundingClientRect();
    return rect ? { x: (clientX - rect.left) * document.size.width / rect.width, y: (clientY - rect.top) * document.size.height / rect.height } : null;
  };

  const onPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    const elementId = (event.target as Element).closest<SVGElement>("[data-element-id]")?.getAttribute("data-element-id");
    const element = elementId ? document.elements.find(candidate => candidate.id === elementId) : undefined;
    props.onSelect(element?.id ?? null);
    if (!element || locked) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    setDrag({ elementId: element.id, startX: event.clientX, startY: event.clientY, originX: element.x, originY: element.y, dx: 0, dy: 0 });
  };
  const onPointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    const rect = paper.current?.getBoundingClientRect();
    if (!drag || !rect) return;
    setDrag({ ...drag, dx: (event.clientX - drag.startX) * document.size.width / rect.width, dy: (event.clientY - drag.startY) * document.size.height / rect.height });
  };
  const onPointerUp = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!drag) return;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    const dx = Math.round(drag.dx), dy = Math.round(drag.dy);
    setDrag(null);
    if (!dx && !dy) return;
    const element = document.elements.find(candidate => candidate.id === drag.elementId);
    const moved = { x: drag.originX + dx, y: drag.originY + dy };
    const position = element?.type === "image"
      ? constrainImageGeometry({ ...moved, width: element.width, height: element.height }, element.rotation ?? 0, document.size)
      : moved;
    props.onMove(drag.elementId, position.x, position.y);
  };

  const startResize = (event: React.PointerEvent<HTMLButtonElement>, corner: ResizeCorner) => {
    const element = document.elements.find(candidate => candidate.id === selectedId);
    if (element?.type !== "image" || locked) return;
    event.preventDefault();
    event.stopPropagation();
    event.currentTarget.setPointerCapture(event.pointerId);
    setResize({ element, corner, pointerId: event.pointerId, geometry: { x: element.x, y: element.y, width: element.width, height: element.height } });
  };
  const moveResize = (event: React.PointerEvent<HTMLButtonElement>) => {
    if (!resize || event.pointerId !== resize.pointerId) return;
    const point = toDots(event.clientX, event.clientY);
    if (point) setResize({ ...resize, geometry: resizeImageFromCorner(resize.element, resize.corner, point, document.size) });
  };
  const finishResize = (event: React.PointerEvent<HTMLButtonElement>) => {
    if (!resize || event.pointerId !== resize.pointerId) return;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    const point = toDots(event.clientX, event.clientY);
    const geometry = point ? resizeImageFromCorner(resize.element, resize.corner, point, document.size) : resize.geometry;
    setResize(null);
    props.onResize(resize.element.id, geometry);
  };

  const { width, height } = document.size;
  const percent = (value: number, of: number) => `${value / of * 100}%`;
  const frame: React.CSSProperties | undefined = selected ? {
    left: percent(selected.x, width), top: percent(selected.y, height),
    width: percent(selected.width, width), height: percent(selected.height, height),
    transform: selected.type === "image" ? `rotate(${selected.rotation ?? 0}deg)` : undefined,
  } : undefined;
  const hasPages = Boolean(props.previousPage || props.nextPage);

  return <div className={`stage ${hasPages ? "has-pages" : ""} ${dropTarget ? "is-drop-target" : ""} zoom-${zoom}`}
    onDragEnter={(event) => { event.preventDefault(); setDropTarget(true); }} onDragOver={event => event.preventDefault()}
    onDragLeave={() => setDropTarget(false)}
    onDrop={(event) => { event.preventDefault(); setDropTarget(false); props.onDropFiles(Array.from(event.dataTransfer.files)); }}>
    {dropTarget && <div className="drop-overlay">Drop image or PDF</div>}
    <div className="stage-inner" style={{ "--label-aspect": width / height, "--label-width-mm": width / 8 } as React.CSSProperties}>
      {previousMarkup !== null && <button className="page-peek page-peek-left" aria-label="Previous page preview" disabled={locked}
        onClick={() => props.onPage(-1)}><span dangerouslySetInnerHTML={{ __html: previousMarkup }} /></button>}
      {nextMarkup !== null && <button className="page-peek page-peek-right" aria-label="Next page preview" disabled={locked}
        onClick={() => props.onPage(1)}><span dangerouslySetInnerHTML={{ __html: nextMarkup }} /></button>}
      <div className="print-zone">
        <Rulers size={document.size} />
        <div ref={attachPaper} className={`paper-frame ${cropping ? "is-cropping" : ""} ${showDots ? "shows-dots" : ""}`}
          onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp} onPointerCancel={() => setDrag(null)}>
          <div className="paper-svg" dangerouslySetInnerHTML={{ __html: markup }} />
          <canvas ref={dots} className={`paper-dots ${pixelsPerDot * window.devicePixelRatio >= 1 ? "is-crisp" : ""}`}
            hidden={!showDots} aria-hidden="true" />
          {guides && !cropping && <div className="safe-zone" aria-hidden="true"
            style={{ inset: `${percent(SAFE_MARGIN_DOTS, height)} ${percent(SAFE_MARGIN_DOTS, width)}` }} />}
          {document.elements.length === 0 && !cropping && <p className="paper-empty">Drop, paste or import<br />an image or PDF</p>}
          {selected && !cropping && <div className={`selection-frame is-${selected.type}`} style={frame} aria-label={`Selected ${selected.type} frame`}>
            {selected.type === "image" && <>
              {RESIZE_CORNERS.map(({ corner, name, className }) => <button key={name} className={`resize-handle ${className}`} type="button"
                aria-label={`Resize from ${name} corner`} disabled={locked} onPointerDown={event => startResize(event, corner)}
                onPointerMove={moveResize} onPointerUp={finishResize} onPointerCancel={() => setResize(null)} />)}
              <button className="turn-handle" type="button" aria-label="Turn a quarter turn" title="Turn a quarter turn" disabled={locked}
                onPointerDown={event => event.stopPropagation()} onClick={props.onRotate}><Icon name="rotate" size={14} /></button>
            </>}
          </div>}
        </div>
      </div>
    </div>
  </div>;
}
