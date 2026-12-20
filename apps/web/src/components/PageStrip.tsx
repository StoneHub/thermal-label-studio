import React, { useRef } from "react";
import { Icon } from "./icons";

interface Props {
  pageIndex: number;
  pageCount: number;
  disabled: boolean;
  printAllDisabled: boolean;
  onPage(index: number): void;
  onPrintAll(): void;
}

/** Page controls for a multi-page PDF. Each page is its own LabelDocument. */
export function PageStrip({ pageIndex, pageCount, disabled, printAllDisabled, onPage, onPrintAll }: Props) {
  const swipe = useRef<{ x: number; y: number } | null>(null);
  return <nav className="page-strip" aria-label="PDF pages"
    onTouchStart={(event) => { const touch = event.touches[0]; swipe.current = { x: touch.clientX, y: touch.clientY }; }}
    onTouchEnd={(event) => {
      const start = swipe.current;
      swipe.current = null;
      const touch = event.changedTouches[0];
      if (start && touch && Math.abs(touch.clientX - start.x) > 60 && Math.abs(touch.clientY - start.y) < 40) {
        event.preventDefault();
        onPage(pageIndex + (touch.clientX < start.x ? 1 : -1));
      }
    }} onTouchCancel={() => { swipe.current = null; }}>
    <button type="button" className="button page-step" onClick={() => onPage(pageIndex - 1)} disabled={pageIndex === 0 || disabled}><Icon name="previous" size={14} />Previous</button>
    <span className="page-count" aria-live="polite">Page {pageIndex + 1} of {pageCount}</span>
    <button type="button" className="button page-step" onClick={() => onPage(pageIndex + 1)} disabled={pageIndex === pageCount - 1 || disabled}>Next<Icon name="next" size={14} /></button>
    <button type="button" className="button button-quiet print-all" onClick={onPrintAll} disabled={printAllDisabled}>Print all {pageCount} pages…</button>
  </nav>;
}
