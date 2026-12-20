import React from "react";
import type { LabelElement } from "@tls/core";

const describe = (element: LabelElement): string => (
  element.type === "text" ? element.text || "Empty text" : element.type === "image" ? element.alt || "Image" : "Rectangle");

/** The current page's elements, back to front. */
export function LayerList({ elements, selectedId, onSelect }: {
  elements: readonly LabelElement[];
  selectedId: string | null;
  onSelect(elementId: string): void;
}) {
  if (elements.length === 0) return <p className="quiet-line">No elements</p>;
  return <div className="layer-list">{elements.map((element, index) => <button className={`layer-row ${selectedId === element.id ? "selected" : ""}`}
    aria-pressed={selectedId === element.id} type="button" key={element.id} onClick={() => onSelect(element.id)}>
    <span className="layer-number">{String(index + 1).padStart(2, "0")}</span>
    <span className="layer-label">{describe(element)}</span>
    <span className="layer-kind">{element.type}</span>
  </button>)}</div>;
}
