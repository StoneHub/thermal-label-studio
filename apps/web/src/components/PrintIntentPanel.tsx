import React from "react";
import type { PrintOutcome } from "../hooks/usePrintRun";
import type { PrinterState } from "../hooks/usePrinter";
import { describeMedia, type DotSize } from "../lib/labelMedia";
import { LABEL_PRINTER_PROFILE } from "../lib/printIntent";

export interface PrintCheck { id: string; label: string; ok: boolean }

interface Props {
  size: DotSize;
  pageCount: number;
  checks: PrintCheck[];
  /** Share of the print zone that prints black, or null while the dots are prepared. */
  ink: number | null;
  printer: PrinterState;
  printing: boolean;
  outcome: PrintOutcome | null;
}

const shortId = (value: string) => value.slice(0, 8);

/** What will be sent to the printer, whether it can be sent, and what the print node last answered. */
export function PrintIntentPanel({ size, pageCount, checks, ink, printer, printing, outcome }: Props) {
  const media = describeMedia(size);
  const status = printer.status;
  return <div className="panel-stack">
    <dl className="facts">
      <div><dt>PrinterProfile</dt><dd>{LABEL_PRINTER_PROFILE.id}</dd></div>
      <div><dt>Bitmap</dt><dd>{size.width} × {size.height} · 1-bit</dd></div>
      <div><dt>Media</dt><dd>{media.mm}</dd></div>
      <div><dt>Attempts</dt><dd>1 · no retry</dd></div>
      <div><dt>Ink</dt><dd>{ink === null ? "—" : `${(ink * 100).toFixed(1)}%`}</dd></div>
    </dl>
    <ul className="checks" aria-label="Print readiness">
      {checks.map(check => <li key={check.id} className={check.ok ? "is-ok" : "is-blocked"}>
        <span className="check-dot" aria-hidden="true" />{check.label}<span className="check-state">{check.ok ? "OK" : "Blocked"}</span></li>)}
    </ul>
    <div className="printer-card">
      <span className={`printer-indicator ${status?.ready ? "ready" : ""}`} aria-hidden="true" />
      <strong>{status?.ready ? "Printer ready" : status ? "Printer unavailable" : "Checking printer…"}</strong>
      {status && <p>{status.detail}</p>}
    </div>
    <button className="button" type="button" onClick={() => { void printer.refresh(); }} disabled={printer.checking || printing}>
      {printer.checking ? "Checking…" : "Refresh status"}</button>
    {outcome && <>
      <h3 className="subsection-title">TransportReceipt</h3>
      <dl className="facts">
        <div><dt>State</dt><dd className={outcome.stopped ? "is-blocked" : "is-ok"}>{outcome.stopped ? "stopped" : "accepted"} · {outcome.accepted} of {outcome.total}</dd></div>
        <div><dt>Task</dt><dd>{shortId(outcome.intent.taskId)}</dd></div>
        <div><dt>SHA-256</dt><dd>{shortId(outcome.intent.sha256)}</dd></div>
        <div><dt>Black dots</dt><dd>{outcome.intent.blackPixelCount.toLocaleString("en-US")}</dd></div>
        {outcome.receipt && <div><dt>Detail</dt><dd>{outcome.receipt.detail}</dd></div>}
      </dl>
    </>}
    <h3 className="subsection-title">Session</h3>
    <dl className="facts">
      <div><dt>Editor</dt><dd>This browser · memory only</dd></div>
      <div><dt>Pages</dt><dd>{pageCount}</dd></div>
      <div><dt>MCP</dt><dd>Separate session · not synced</dd></div>
      <div><dt>Shared</dt><dd>Uploads · printer</dd></div>
      <div><dt>MCP endpoint</dt><dd>{printer.nodeReachable ? new URL("./mcp", window.location.href).href : "—"}</dd></div>
    </dl>
  </div>;
}
