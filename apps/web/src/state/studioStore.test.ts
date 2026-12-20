import { describe, expect, it, vi } from "vitest";
import type { LabelDocument } from "@tls/core";
import { createStudioStore } from "./studioStore";
import { initialDocument } from "../lib/editorModel";

const PNG = "data:image/png;base64,iVBORw0KGgo=";
const page = (id: string): LabelDocument => ({
  ...initialDocument, id, name: id,
  elements: [{ id: `${id}-image`, type: "image", source: PNG, x: 0, y: 0, width: 800, height: 1200, fit: "cover" }],
});
const addText = (id: string, text = "Hello") => ({
  type: "add-text" as const, documentId: initialDocument.id, element: { id, text, x: 80, y: 140, width: 640, height: 60 },
});

describe("studio store", () => {
  it("edits the current page, notifies once per change and keeps a per-page history", () => {
    const store = createStudioStore(initialDocument);
    const listener = vi.fn();
    store.subscribe(listener);

    expect(store.execute(addText("a"))?.elements).toHaveLength(1);
    expect(listener).toHaveBeenCalledTimes(1);
    expect(store.getSnapshot().canUndo).toBe(true);

    // A command that changes nothing is not an edit.
    store.execute({ type: "move-element", documentId: initialDocument.id, elementId: "a", x: 80, y: 140 });
    expect(listener).toHaveBeenCalledTimes(1);

    expect(store.undo()).toBe(true);
    expect(store.getSnapshot().document.elements).toHaveLength(0);
    expect(store.getSnapshot().canRedo).toBe(true);
    expect(store.redo()).toBe(true);
    expect(store.getSnapshot().document.elements).toHaveLength(1);
    expect(store.undo() && store.undo()).toBe(false);
  });

  it("returns null and changes nothing for an invalid command", () => {
    const store = createStudioStore(initialDocument);
    const before = store.getSnapshot();
    expect(store.execute({ type: "remove-element", documentId: initialDocument.id, elementId: "missing" })).toBeNull();
    expect(store.getSnapshot()).toBe(before);
  });

  it("drops a selection whose element is gone", () => {
    const store = createStudioStore(initialDocument);
    store.execute(addText("a"));
    store.select("a");
    expect(store.getSnapshot().selectedId).toBe("a");
    store.undo();
    expect(store.getSnapshot().selectedId).toBeNull();
    store.redo();
    expect(store.getSnapshot().selectedId).toBeNull();
  });

  it("replaces a pristine empty page with imported pages and appends to real work", () => {
    const store = createStudioStore(initialDocument);
    store.appendPages([page("p1"), page("p2")]);
    expect(store.getSnapshot().documents.map(document => document.id)).toEqual(["p1", "p2"]);
    expect(store.getSnapshot().pageIndex).toBe(0);

    store.appendPages([page("p3")]);
    expect(store.getSnapshot().documents.map(document => document.id)).toEqual(["p1", "p2", "p3"]);
    expect(store.getSnapshot().pageIndex).toBe(2);

    const edited = createStudioStore(initialDocument);
    edited.execute(addText("a"));
    edited.undo();
    edited.appendPages([page("p1")]);
    // An undone edit is still work the person can redo, so the page stays.
    expect(edited.getSnapshot().documents).toHaveLength(2);
  });

  it("keeps each page's edits and history apart", () => {
    const store = createStudioStore(initialDocument);
    store.appendPages([page("p1"), page("p2")]);
    store.execute({ type: "update-image", documentId: "p1", elementId: "p1-image", fit: "contain" });
    expect(store.selectPage(1)).toBe(true);
    expect(store.getSnapshot().canUndo).toBe(false);
    expect(store.selectPage(1)).toBe(false);
    expect(store.selectPage(5)).toBe(false);
    store.selectPage(0);
    expect(store.getSnapshot().canUndo).toBe(true);
    expect(store.getSnapshot().document.elements[0]).toMatchObject({ fit: "contain" });
  });

  it("pastes a copied element onto another page, stepping aside when the spot is taken", () => {
    const store = createStudioStore(initialDocument);
    store.appendPages([page("p1"), page("p2")]);
    store.execute({ type: "add-text", documentId: "p1", element: { id: "note", text: "FRAGILE", x: 80, y: 140, width: 640, height: 60 } });
    expect(store.copySelected()).toBe(false);
    store.select("note");
    expect(store.copySelected()).toBe(true);

    store.selectPage(1);
    expect(store.paste("note-2")).toBe("note-2");
    expect(store.getSnapshot().selectedId).toBe("note-2");
    expect(store.getSnapshot().document.elements.at(-1)).toMatchObject({ id: "note-2", text: "FRAGILE", x: 80, y: 140 });

    expect(store.paste("note-3")).toBe("note-3");
    expect(store.getSnapshot().document.elements.at(-1)).toMatchObject({ id: "note-3", x: 100, y: 160 });
    // Each paste is one undoable edit.
    store.undo();
    expect(store.getSnapshot().document.elements.map(element => element.id)).toEqual(["p2-image", "note-2"]);
  });

  it("refuses every change while importing or printing", () => {
    const store = createStudioStore(initialDocument);
    store.appendPages([page("p1"), page("p2")]);
    store.select("p1-image");
    store.copySelected();
    store.execute({ type: "update-image", documentId: "p1", elementId: "p1-image", fit: "contain" });
    store.setBusy("printing");
    const held = store.getSnapshot();
    expect(held.busy).toBe("printing");
    expect(store.execute({ type: "rename-document", documentId: "p1", name: "Changed" })).toBeNull();
    expect(store.undo()).toBe(false);
    expect(store.selectPage(1)).toBe(false);
    expect(store.paste("copy")).toBeNull();
    expect(store.getSnapshot()).toBe(held);
    store.setBusy(null);
    expect(store.undo()).toBe(true);
  });
});
