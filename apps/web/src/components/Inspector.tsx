import React, { useEffect, useRef } from "react";

export type InspectorTab = "edit" | "layers" | "uploads" | "print";

export interface InspectorSection {
  id: InspectorTab;
  /** Short tab and heading label. */
  title: string;
  /** A short state shown beside the heading, such as the selected kind. */
  badge?: string;
  content: React.ReactNode;
}

interface Props {
  /** Docked beside the canvas (wide screens) or a dismissible sheet over it (phones). */
  docked: boolean;
  /** The open sheet tab. Ignored when docked, where every section is visible. */
  tab: InspectorTab | null;
  sections: InspectorSection[];
  /** Focus the text field, not the Close button, when the sheet opens. */
  focusText: boolean;
  onTab(tab: InspectorTab): void;
  onClose(): void;
  rootRef: React.RefObject<HTMLElement>;
}

const FOCUSABLE = "button, input, textarea, [href], [tabindex]:not([tabindex='-1'])";

/** The controls beside the canvas: selection, layers, uploads and the PrintIntent. */
export function Inspector({ docked, tab, sections, focusText, onTab, onClose, rootRef }: Props) {
  const opener = useRef<HTMLElement | null>(null);
  const sheetTab = docked ? null : tab;

  // A sheet is modal: it takes focus, keeps Tab inside, and hands focus back when it closes.
  useEffect(() => {
    if (!sheetTab) {
      opener.current?.focus();
      opener.current = null;
      return;
    }
    const active = window.document.activeElement;
    if (!opener.current && active instanceof HTMLElement && !rootRef.current?.contains(active)) opener.current = active;
    const focusTimer = window.setTimeout(() => {
      const target = sheetTab === "edit" && focusText ? rootRef.current?.querySelector<HTMLElement>("#selected-text")
        : rootRef.current?.querySelector<HTMLElement>("[data-sheet-autofocus]");
      target?.focus({ preventScroll: true });
    }, 0);
    const onTabKey = (event: KeyboardEvent) => {
      if (event.key !== "Tab") return;
      const focusable = Array.from(rootRef.current?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? []).filter(node => !node.hasAttribute("disabled"));
      if (focusable.length === 0) return;
      const first = focusable[0], last = focusable[focusable.length - 1];
      const current = window.document.activeElement;
      if (!rootRef.current?.contains(current)) { event.preventDefault(); (event.shiftKey ? last : first).focus(); }
      else if (event.shiftKey && current === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && current === last) { event.preventDefault(); first.focus(); }
    };
    window.addEventListener("keydown", onTabKey);
    return () => { window.clearTimeout(focusTimer); window.removeEventListener("keydown", onTabKey); };
  }, [focusText, rootRef, sheetTab]);

  if (docked) {
    return <aside className="inspector is-docked" ref={rootRef} aria-label="Inspector">
      {sections.map(section => <section className="inspector-section" key={section.id} id={`inspector-${section.id}`} aria-labelledby={`inspector-${section.id}-title`}>
        <h2 className="section-title" id={`inspector-${section.id}-title`}>{section.title}{section.badge && <span className="section-badge">{section.badge}</span>}</h2>
        {section.content}
      </section>)}
    </aside>;
  }
  const open = sections.find(section => section.id === sheetTab);
  if (!open) return null;
  return <>
    <button className="sheet-backdrop" type="button" aria-label="Close workspace panel" onClick={onClose} />
    <aside className="inspector is-sheet" ref={rootRef} role="dialog" aria-modal="true" aria-label={`${open.title} panel`}>
      <div className="sheet-topline">
        <nav className="sheet-tabs" aria-label="Workspace panels">{sections.map(section => <button key={section.id} type="button"
          className={section.id === open.id ? "active" : ""} aria-current={section.id === open.id ? "page" : undefined}
          onClick={() => onTab(section.id)}>{section.title}</button>)}</nav>
        <button className="button button-quiet" type="button" onClick={onClose} data-sheet-autofocus aria-label="Close panel">Close</button>
      </div>
      <section className="inspector-section" aria-label={open.title}>
        {open.badge && <p className="section-title"><span className="section-badge">{open.badge}</span></p>}
        {open.content}
      </section>
    </aside>
  </>;
}
