import React from "react";
import type { ArtworkHistoryItem } from "../lib/artworkHistory";

/** Originals stored on the print node. */
export function UploadList({ items, loadingId, onOpen, onImport }: {
  items: readonly ArtworkHistoryItem[];
  loadingId: string | null;
  onOpen(item: ArtworkHistoryItem): void;
  onImport(): void;
}) {
  return <div className="panel-stack">
    {items.length > 0 ? <div className="upload-list">{items.map(item => <button className="upload-card" type="button" key={item.id}
      onClick={() => onOpen(item)} disabled={loadingId !== null}>
      {item.mimeType.startsWith("image/") ? <img src={item.sourceUrl} alt="" loading="lazy" decoding="async" /> : <span className="upload-pdf" aria-hidden="true">PDF</span>}
      <span className="upload-name">{item.name}</span>
      {loadingId === item.id && <span className="upload-loading">Loading…</span>}
    </button>)}</div> : <p className="quiet-line">No uploads</p>}
    <button className="button" type="button" onClick={onImport}>Import artwork</button>
  </div>;
}
