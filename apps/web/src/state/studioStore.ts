import type { LabelDocument, LabelElement, WorkspaceCommand } from "@tls/core";
import { createEditorSession } from "../lib/editorSession";
import { pasteCommand } from "../lib/editorModel";

export type EditorSession = ReturnType<typeof createEditorSession>;
/** Work that holds the editor still: nothing may change the pages while it runs. */
export type StudioBusy = "importing" | "printing";

export interface StudioSnapshot {
  /** Every page's LabelDocument, in order. A PDF import adds one page per PDF page. */
  readonly documents: readonly LabelDocument[];
  readonly pageIndex: number;
  /** The page being edited. */
  readonly document: LabelDocument;
  readonly canUndo: boolean;
  readonly canRedo: boolean;
  readonly selectedId: string | null;
  /** A copied element. It survives page changes so it can be pasted onto another page. */
  readonly clipboard: LabelElement | null;
  readonly busy: StudioBusy | null;
}

export interface StudioStore {
  subscribe(listener: () => void): () => void;
  getSnapshot(): StudioSnapshot;
  /** Apply commands to the current page as one undoable edit. Returns null when refused or invalid. */
  execute(commands: WorkspaceCommand | readonly WorkspaceCommand[]): LabelDocument | null;
  undo(): boolean;
  redo(): boolean;
  select(elementId: string | null): void;
  copySelected(): boolean;
  /** Paste the copied element onto the current page and select it. Returns its new id. */
  paste(newId: string): string | null;
  selectPage(index: number): boolean;
  /** Add pages after the existing ones and open the first new page. A pristine empty first page is replaced. */
  appendPages(documents: readonly LabelDocument[]): void;
  setBusy(busy: StudioBusy | null): void;
}

/**
 * The browser editor's whole session: its pages, each with its own edit
 * history, plus the selection and clipboard. It lives in memory only and is
 * separate from any MCP connection's workspace.
 */
export function createStudioStore(initial: LabelDocument): StudioStore {
  let sessions: EditorSession[] = [createEditorSession(initial)];
  let pageIndex = 0;
  let selectedId: string | null = null;
  let clipboard: LabelElement | null = null;
  let busy: StudioBusy | null = null;
  const listeners = new Set<() => void>();

  const build = (): StudioSnapshot => {
    const session = sessions[pageIndex];
    const document = session.current();
    return {
      documents: sessions.map(page => page.current()),
      pageIndex,
      document,
      canUndo: session.canUndo,
      canRedo: session.canRedo,
      selectedId: selectedId !== null && document.elements.some(element => element.id === selectedId) ? selectedId : null,
      clipboard,
      busy,
    };
  };
  let snapshot = build();
  const commit = () => {
    snapshot = build();
    selectedId = snapshot.selectedId;
    for (const listener of listeners) listener();
  };

  const execute: StudioStore["execute"] = (commands) => {
    if (busy) return null;
    try {
      const before = snapshot.document;
      const after = sessions[pageIndex].execute(commands);
      if (after !== before) commit();
      return after;
    } catch {
      return null;
    }
  };

  const travel = (direction: "undo" | "redo"): boolean => {
    const session = sessions[pageIndex];
    if (busy || !(direction === "undo" ? session.canUndo : session.canRedo)) return false;
    session[direction]();
    commit();
    return true;
  };

  return {
    subscribe(listener) {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    getSnapshot: () => snapshot,
    execute,
    undo: () => travel("undo"),
    redo: () => travel("redo"),
    select(elementId) {
      if (elementId === selectedId) return;
      selectedId = elementId;
      commit();
    },
    copySelected() {
      const element = snapshot.document.elements.find(candidate => candidate.id === snapshot.selectedId);
      if (!element) return false;
      clipboard = element;
      commit();
      return true;
    },
    paste(newId) {
      if (!clipboard || busy) return null;
      if (!execute(pasteCommand(clipboard, snapshot.document, newId))) return null;
      selectedId = newId;
      commit();
      return newId;
    },
    selectPage(index) {
      if (busy || !Number.isInteger(index) || index < 0 || index >= sessions.length || index === pageIndex) return false;
      pageIndex = index;
      selectedId = null;
      commit();
      return true;
    },
    appendPages(documents) {
      if (documents.length === 0) return;
      const first = sessions[0];
      // An undone edit can still be redone, so only a page with no history at all is replaced.
      const pristine = sessions.length === 1 && first.current().elements.length === 0 && !first.canUndo && !first.canRedo;
      const kept = pristine ? [] : sessions;
      sessions = [...kept, ...documents.map(createEditorSession)];
      pageIndex = kept.length;
      selectedId = null;
      commit();
    },
    setBusy(next) {
      if (next === busy) return;
      busy = next;
      commit();
    },
  };
}
