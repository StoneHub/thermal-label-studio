import React, { useState } from "react";

interface Props {
  name: string;
  printerReady: boolean;
  printLabel: string;
  printDisabled: boolean;
  printTitle?: string;
  onRename(name: string): void;
  onPrinter(): void;
  onPrint(): void;
}

/** The label's name, the session it lives in, printer readiness, and Print. */
export function TopBar({ name, printerReady, printLabel, printDisabled, printTitle, onRename, onPrinter, onPrint }: Props) {
  const [draft, setDraft] = useState<string | null>(null);
  const commit = () => {
    const next = draft?.trim();
    setDraft(null);
    if (next && next !== name) onRename(next);
  };
  return <header className="top-bar">
    <span className="brand-mark" aria-hidden="true">TL</span>
    <div className="name-field"><input aria-label="Label name" value={draft ?? name} onChange={event => setDraft(event.target.value)}
      onBlur={commit} onKeyDown={(event) => { if (event.key === "Enter") commit(); }} /></div>
    <span className="session-chip"><b>Session</b> Browser</span>
    <div className="top-bar-actions">
      <button className="printer-button" type="button" onClick={onPrinter} aria-label="Open printer details">
        <span className={`printer-indicator ${printerReady ? "ready" : ""}`} aria-hidden="true" />
        <span className="printer-label">{printerReady ? "Ready" : "Printer"}</span>
      </button>
      <button className="button button-primary print-button" type="button" onClick={onPrint} disabled={printDisabled} title={printTitle}>{printLabel}</button>
    </div>
  </header>;
}
