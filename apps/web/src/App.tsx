import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import type { LabelImageCrop, LabelImageElement, WorkspaceCommand } from "@tls/core";
import { CanvasBar } from "./components/CanvasBar";
import { CanvasCrop } from "./components/CanvasCrop";
import { Inspector, type InspectorSection, type InspectorTab } from "./components/Inspector";
import { LabelCanvas, type CanvasView, type CanvasZoom } from "./components/LabelCanvas";
import { LayerList } from "./components/LayerList";
import { PageStrip } from "./components/PageStrip";
import { PrintIntentPanel, type PrintCheck } from "./components/PrintIntentPanel";
import { SelectionPanel } from "./components/SelectionPanel";
import { ToolBar } from "./components/ToolBar";
import { TopBar } from "./components/TopBar";
import { UploadList } from "./components/UploadList";
import { useArtworkHistory } from "./hooks/useArtworkHistory";
import { useMediaQuery } from "./hooks/useMediaQuery";
import { usePrintRun } from "./hooks/usePrintRun";
import { usePrinter } from "./hooks/usePrinter";
import { useStudio } from "./hooks/useStudio";
import { useThermalPreview } from "./hooks/useThermalPreview";
import { useToast } from "./hooks/useToast";
import type { ArtworkHistoryItem } from "./lib/artworkHistory";
import { clipboardArtworkFiles, importArtworkPages } from "./lib/artworkImport";
import { documentFromArtwork } from "./lib/documentPages";
import {
  constrainImageGeometry, frameImageToLabel, imageScalePercent, nudgeElement, placeImportedImage,
  scaleImageToPercent, withElementGeometry, type ElementGeometry,
} from "./lib/editorModel";
import { textHeightFor, textOverflows } from "./lib/textMeasure";

type TextDraft = { elementId: string; text: string };
type ScaleDraft = { elementId: string; percent: number };

const ARROWS: Record<string, { x: number; y: number }> = {
  ArrowLeft: { x: -1, y: 0 }, ArrowRight: { x: 1, y: 0 }, ArrowUp: { x: 0, y: -1 }, ArrowDown: { x: 0, y: 1 },
};
const isTyping = (target: EventTarget | null) => target instanceof HTMLElement && (target.tagName === "INPUT" || target.tagName === "TEXTAREA");
const newId = (kind: string) => `${kind}-${crypto.randomUUID()}`;

const App: React.FC = () => {
  const [snapshot, store] = useStudio();
  const { document, documents, pageIndex, selectedId, busy } = snapshot;
  const [toast, notify] = useToast();
  const printer = usePrinter();
  const uploads = useArtworkHistory(() => notify("Uploads unavailable"));
  const thermal = useThermalPreview(document);
  const docked = useMediaQuery("(min-width: 960px)");

  const [tab, setTab] = useState<InspectorTab | null>(null);
  const [view, setView] = useState<CanvasView>("thermal");
  const [zoom, setZoom] = useState<CanvasZoom>("fit");
  const [guides, setGuides] = useState(true);
  const [pixelsPerDot, setPixelsPerDot] = useState(1);
  const [cropImage, setCropImage] = useState<LabelImageElement | null>(null);
  const [scaleDraft, setScaleDraft] = useState<ScaleDraft | null>(null);
  const [textDraft, setTextDraftState] = useState<TextDraft | null>(null);
  const textDraftRef = useRef<TextDraft | null>(null);
  const [paperNode, setPaperNode] = useState<HTMLDivElement | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const inspector = useRef<HTMLElement>(null);

  const selected = document.elements.find(element => element.id === selectedId);
  const selectedText = selected?.type === "text" ? selected : null;
  const images = document.elements.filter((element): element is LabelImageElement => element.type === "image");
  const cropTarget = selected?.type === "image" ? selected : !selected && images.length === 1 ? images[0] : null;

  // ── Text draft: typing previews live and becomes one edit when committed ──
  const setTextDraft = useCallback((next: TextDraft | null) => { textDraftRef.current = next; setTextDraftState(next); }, []);
  const draftText = selectedText ? (textDraft?.elementId === selectedText.id ? textDraft.text : selectedText.text) : "";
  const draftHeight = selectedText ? textHeightFor(selectedText, draftText) : 0;
  const textPending = selectedText !== null && (draftText !== selectedText.text || draftHeight !== selectedText.height);
  const overflow = textOverflows(document) || (selectedText !== null && selectedText.y + draftHeight > document.size.height);
  const printBlocked = textPending || overflow || cropImage !== null;

  const apply = useCallback((commands: WorkspaceCommand | readonly WorkspaceCommand[]) => {
    if (store.getSnapshot().busy) return null;
    const next = store.execute(commands);
    if (!next) notify("That change could not be applied.");
    return next;
  }, [notify, store]);

  const commitText = useCallback(() => {
    const current = store.getSnapshot();
    if (current.busy) return;
    const draft = textDraftRef.current;
    if (draft) setTextDraft(null);
    const element = current.document.elements.find(candidate => candidate.id === (draft?.elementId ?? current.selectedId));
    if (element?.type !== "text") return;
    const text = draft ? draft.text : element.text;
    const height = textHeightFor(element, text);
    if (element.text === text && height === element.height) return;
    const commands: WorkspaceCommand[] = [{ type: "update-text", documentId: current.document.id, elementId: element.id, text }];
    if (height !== element.height) {
      commands.push({ type: "resize-element", documentId: current.document.id, elementId: element.id, x: element.x, y: element.y, width: element.width, height });
    }
    if (apply(commands)) notify("Text updated");
  }, [apply, notify, setTextDraft, store]);

  const selectElement = useCallback((elementId: string | null) => { commitText(); store.select(elementId); }, [commitText, store]);
  const closeSheet = useCallback(() => { commitText(); setTab(null); }, [commitText]);
  const clearDrafts = useCallback(() => { setTextDraft(null); setScaleDraft(null); }, [setTextDraft]);

  // ── History, pages ──
  const travel = useCallback((direction: "undo" | "redo") => {
    if (!store[direction]()) return;
    clearDrafts();
    notify(direction === "undo" ? "Edit undone" : "Edit restored");
  }, [clearDrafts, notify, store]);

  const selectPage = useCallback((index: number) => {
    commitText();
    if (!store.selectPage(index)) return;
    // A crop in progress belongs to the page it started on.
    setCropImage(null);
    clearDrafts();
    setTab(null);
  }, [clearDrafts, commitText, store]);

  // ── Elements ──
  const addText = useCallback(() => {
    commitText();
    const current = store.getSnapshot().document;
    const id = `text-${Date.now().toString(36)}`;
    if (!apply({ type: "add-text", documentId: current.id, element: { id, type: "text", text: "", x: 80, y: 140, width: 640, height: 160, fontSize: 42, fontFamily: "Arial, sans-serif", fontWeight: 700, fill: "#000000" } })) return;
    flushSync(() => { store.select(id); setTab("edit"); });
    // Focus inside the tap so phones raise the keyboard.
    inspector.current?.querySelector<HTMLTextAreaElement>("#selected-text")?.focus({ preventScroll: true });
    notify("Text added");
  }, [apply, commitText, notify, store]);

  const setTextSize = useCallback((fontSize: number) => {
    commitText();
    const current = store.getSnapshot();
    const element = current.document.elements.find(candidate => candidate.id === current.selectedId);
    if (element?.type !== "text") return;
    const height = textHeightFor({ ...element, fontSize });
    if (apply([
      { type: "update-text", documentId: current.document.id, elementId: element.id, updates: { fontSize } },
      { type: "resize-element", documentId: current.document.id, elementId: element.id, x: element.x, y: element.y, width: element.width, height },
    ])) notify(`Text size ${fontSize} dots`);
  }, [apply, commitText, notify, store]);

  const duplicateSelected = useCallback(() => {
    if (!selected) return;
    const copyId = newId(selected.type);
    if (!apply({ type: "duplicate-element", documentId: document.id, elementId: selected.id, newElementId: copyId })) return;
    store.select(copyId);
    notify("Element duplicated");
  }, [apply, document.id, notify, selected, store]);
  const copySelected = useCallback(() => { if (store.copySelected()) notify("Element copied"); }, [notify, store]);
  const pasteElement = useCallback(() => {
    const copied = store.getSnapshot().clipboard;
    if (!copied) { duplicateSelected(); return; }
    commitText();
    if (store.paste(newId(copied.type))) notify("Element pasted");
  }, [commitText, duplicateSelected, notify, store]);
  const removeSelected = useCallback(() => {
    if (selected && apply({ type: "remove-element", documentId: document.id, elementId: selected.id })) notify("Element deleted");
  }, [apply, document.id, notify, selected]);

  const moveElement = useCallback((elementId: string, x: number, y: number) => {
    apply({ type: "move-element", documentId: document.id, elementId, x, y });
  }, [apply, document.id]);
  const resizeElement = useCallback((elementId: string, geometry: ElementGeometry) => {
    apply({ type: "resize-element", documentId: document.id, elementId, ...geometry });
  }, [apply, document.id]);

  // ── Images ──
  const frameImage = useCallback((fit: "contain" | "cover") => {
    if (selected?.type !== "image") return;
    if (apply([
      { type: "resize-element", documentId: document.id, elementId: selected.id, ...frameImageToLabel(selected, document.size) },
      { type: "update-image", documentId: document.id, elementId: selected.id, fit },
    ])) notify(fit === "cover" ? "Fills label" : "Whole image fitted");
  }, [apply, document.id, document.size, notify, selected]);

  const commitScale = useCallback((percent?: number) => {
    const draft = percent === undefined ? scaleDraft : selected ? { elementId: selected.id, percent } : null;
    setScaleDraft(null);
    if (!draft || selected?.type !== "image" || selected.id !== draft.elementId) return;
    const geometry = scaleImageToPercent(selected, document.size, draft.percent);
    if (geometry.x === selected.x && geometry.y === selected.y && geometry.width === selected.width && geometry.height === selected.height) return;
    if (apply({ type: "resize-element", documentId: document.id, elementId: selected.id, ...geometry })) {
      notify(`Image size ${imageScalePercent({ ...selected, ...geometry }, document.size)}%`);
    }
  }, [apply, document.id, document.size, notify, scaleDraft, selected]);

  const rotateImage = useCallback((direction: -1 | 1) => {
    if (selected?.type !== "image") return;
    const turns = [0, 90, 180, 270] as const;
    const rotation = turns[(turns.indexOf(selected.rotation ?? 0) + direction + turns.length) % turns.length];
    const snapped = frameImageToLabel(selected, document.size);
    const fillsLabel = selected.x === snapped.x && selected.y === snapped.y && selected.width === snapped.width && selected.height === snapped.height;
    const turned = { ...selected, rotation };
    // An image framed to the label stays framed; a placed image keeps its size and stays on the label.
    const geometry = fillsLabel ? frameImageToLabel(turned, document.size) : constrainImageGeometry(turned, rotation, document.size);
    if (apply([
      { type: "update-image", documentId: document.id, elementId: selected.id, rotation },
      { type: "resize-element", documentId: document.id, elementId: selected.id, ...geometry },
    ])) notify(`Rotated to ${rotation}°`);
  }, [apply, document.id, document.size, notify, selected]);

  const beginCrop = useCallback(() => {
    if (!cropTarget || store.getSnapshot().busy) return;
    store.select(cropTarget.id);
    setTab(null);
    setCropImage(cropTarget);
  }, [cropTarget, store]);
  const applyCrop = useCallback((crop: LabelImageCrop | null, rotation: NonNullable<LabelImageElement["rotation"]>) => {
    if (!cropImage) return;
    if (apply([
      { type: "update-image", documentId: document.id, elementId: cropImage.id, crop, rotation, fit: "contain" },
      { type: "resize-element", documentId: document.id, elementId: cropImage.id, ...frameImageToLabel({ ...cropImage, rotation }, document.size) },
    ])) {
      setCropImage(null);
      notify("Crop applied");
    }
  }, [apply, cropImage, document.id, document.size, notify]);

  // ── Import: files, drops, pastes and stored uploads all arrive here ──
  const addArtwork = useCallback(async (file: File, saveOriginal = true): Promise<boolean> => {
    if (store.getSnapshot().busy) return false;
    commitText();
    store.setBusy("importing");
    try {
      const pages = await importArtworkPages(file);
      store.setBusy(null);
      const uploadName = file.name.trim() || pages[0].name;
      if (pages[0].sourceKind === "pdf-page") {
        // Each PDF page is its own LabelDocument.
        store.appendPages(pages.map(artwork => documentFromArtwork(artwork, `pdf-${crypto.randomUUID()}`)));
      } else {
        const current = store.getSnapshot().document;
        const added = store.execute({ type: "add-image", documentId: current.id,
          element: { id: newId("image"), type: "image", source: pages[0].dataUrl, alt: pages[0].name, ...placeImportedImage(pages[0], current.size) } });
        if (!added) throw new Error("That file could not be added.");
      }
      store.select(null);
      clearDrafts();
      setTab(null);
      // Saving the original is optional and never holds up editing.
      if (saveOriginal) void uploads.remember(file).catch(() => notify(`${uploadName} imported · not saved to uploads`));
      notify(pages[0].sourceKind === "pdf-page"
        ? `${uploadName} · ${pages.length} ${pages.length === 1 ? "page" : "pages"} imported`
        : `${pages[0].name} imported`);
      return true;
    } catch (error) {
      notify(error instanceof Error ? error.message : "That file could not be added.");
      return false;
    } finally {
      store.setBusy(null);
    }
  }, [clearDrafts, commitText, notify, store, uploads]);
  const addFiles = useCallback(async (files: readonly File[]) => { for (const file of files) await addArtwork(file); }, [addArtwork]);
  const openUpload = useCallback(async (item: ArtworkHistoryItem) => {
    try {
      const file = await uploads.open(item);
      if (file) await addArtwork(file, false);
    } catch (error) {
      notify(error instanceof Error ? error.message : "That upload could not be loaded.");
    }
  }, [addArtwork, notify, uploads]);

  // ── Printing ──
  const guard = useRef({ printBlocked, overflow });
  guard.current = { printBlocked, overflow };
  const blockedReason = useCallback(() => !guard.current.printBlocked ? null
    : guard.current.overflow ? "Text extends below the printable label. Move or shorten it before printing."
    : "Apply the current text before printing.", []);
  const printRun = usePrintRun({ store, refreshPrinter: printer.refresh, blockedReason });
  const printerReady = printer.status?.ready === true;

  // ── Keyboard and clipboard ──
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (cropImage) return;
      const typing = isTyping(event.target);
      const modifier = event.metaKey || event.ctrlKey;
      const key = event.key.toLowerCase();
      const sheetOpen = tab !== null && !docked;
      if (modifier && !typing && (key === "z" || key === "y")) { event.preventDefault(); travel(event.shiftKey || key === "y" ? "redo" : "undo"); }
      else if (event.key === "Escape" && sheetOpen) { event.preventDefault(); closeSheet(); }
      else if (event.key === "Escape" && !typing) selectElement(null);
      else if (typing || sheetOpen) return;
      else if (modifier && key === "c") { event.preventDefault(); copySelected(); }
      else if (modifier && key === "d") { event.preventDefault(); duplicateSelected(); }
      else if (event.key === "Delete" || event.key === "Backspace") { event.preventDefault(); removeSelected(); }
      else if (ARROWS[event.key] && selected && !modifier) {
        event.preventDefault();
        // One press, one dot (ten with Shift), one undoable edit. Held keys do not flood the history.
        if (event.repeat) return;
        const step = event.shiftKey ? 10 : 1;
        const position = nudgeElement(selected, ARROWS[event.key].x * step, ARROWS[event.key].y * step, document.size);
        moveElement(selected.id, position.x, position.y);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [closeSheet, copySelected, cropImage, docked, document.size, duplicateSelected, moveElement, removeSelected, selectElement, selected, tab, travel]);

  useEffect(() => {
    const onPaste = (event: ClipboardEvent) => {
      if (cropImage) return;
      const files = clipboardArtworkFiles(event.clipboardData);
      if (files.length > 0) { event.preventDefault(); void addFiles(files); return; }
      if (!isTyping(event.target) && (store.getSnapshot().clipboard || selectedId)) { event.preventDefault(); pasteElement(); }
    };
    window.addEventListener("paste", onPaste);
    return () => window.removeEventListener("paste", onPaste);
  }, [addFiles, cropImage, pasteElement, selectedId, store]);

  // ── What the canvas shows: the document plus any draft from the inspector ──
  const draftDocument = useMemo(() => {
    let next = document;
    const scaling = scaleDraft ? document.elements.find(element => element.id === scaleDraft.elementId) : undefined;
    if (scaleDraft && scaling?.type === "image") next = withElementGeometry(next, scaling.id, scaleImageToPercent(scaling, document.size, scaleDraft.percent));
    if (textPending && selectedText) {
      next = { ...next, elements: next.elements.map(element => element.id === selectedText.id ? { ...element, text: draftText, height: draftHeight } : element) };
    }
    return next;
  }, [document, draftHeight, draftText, scaleDraft, selectedText, textPending]);

  const openControls = () => {
    if (!selected && document.elements.length === 1) store.select(document.elements[0].id);
    setTab(selected || document.elements.length === 1 ? "edit" : document.elements.length > 1 ? "layers" : "uploads");
  };
  const openPrinter = () => {
    if (docked) window.document.getElementById("inspector-print")?.scrollIntoView({ block: "start" });
    else setTab("print");
  };

  const checks: PrintCheck[] = [
    { id: "content", label: "Content", ok: document.elements.length > 0 },
    { id: "text", label: "Text applied", ok: !textPending },
    { id: "bounds", label: "Text inside label", ok: !overflow },
    { id: "printer", label: "Printer ready", ok: printerReady },
  ];
  const sections: InspectorSection[] = [
    { id: "edit", title: docked ? "Selection" : "Edit", badge: selected?.type, content: <SelectionPanel
      selected={selected} label={document.size} disabled={busy !== null} textDraft={draftText} textPending={textPending}
      scaleDraft={scaleDraft && scaleDraft.elementId === selected?.id ? scaleDraft.percent : null} canPaste={snapshot.clipboard !== null}
      onTextDraft={text => selectedText && setTextDraft({ elementId: selectedText.id, text })} onTextCommit={commitText}
      onTextDone={closeSheet} onTextSize={setTextSize} onCrop={beginCrop} onFrame={frameImage} onRotate={rotateImage}
      onScaleDraft={percent => selected && setScaleDraft({ elementId: selected.id, percent })} onScaleCommit={commitScale}
      onCopy={copySelected} onPaste={pasteElement} onDuplicate={duplicateSelected} onDelete={removeSelected} /> },
    { id: "layers", title: "Layers", badge: String(document.elements.length), content: <LayerList elements={document.elements} selectedId={selectedId}
      onSelect={(elementId) => { selectElement(elementId); if (!docked) setTab("edit"); }} /> },
    { id: "uploads", title: "Uploads", badge: "Shared", content: <UploadList items={uploads.items} loadingId={uploads.loadingId}
      onOpen={(item) => { void openUpload(item); }} onImport={() => fileInput.current?.click()} /> },
    { id: "print", title: "Print intent", content: <PrintIntentPanel size={document.size} pageCount={documents.length} checks={checks}
      ink={thermal.ink} printer={printer} printing={busy === "printing"} outcome={printRun.outcome} /> },
  ];

  return (
    <main className={`studio view-${view} ${docked ? "is-wide" : "is-narrow"}`}>
      {busy === "importing" && <div className="import-progress" role="status">Importing pages…</div>}
      <TopBar name={document.name} printerReady={printerReady}
        printLabel={busy === "printing" ? "Printing…" : documents.length > 1 ? "Print this page" : "Print"}
        printDisabled={busy !== null || !printerReady || document.elements.length === 0 || printBlocked}
        printTitle={printBlocked ? "Resolve text before printing" : undefined}
        onRename={(name) => { if (apply({ type: "rename-document", documentId: document.id, name })) notify(`Renamed to ${name}`); }}
        onPrinter={openPrinter} onPrint={() => { void printRun.print(); }} />
      {(printRun.message || overflow) && <div className="alerts">
        {printRun.message && <div className="print-feedback" role="status">{printRun.message}
          <button className="button button-quiet" onClick={printRun.dismiss} disabled={busy === "printing"} aria-label="Dismiss print message">Dismiss</button></div>}
        {overflow && <div className="print-feedback is-warning" role="alert">Text extends below the printable label. Move or shorten it before printing.</div>}
      </div>}
      <input className="visually-hidden" hidden ref={fileInput} type="file" accept="image/*,.pdf,application/pdf" multiple aria-label="Import artwork file"
        onChange={(event) => { const files = Array.from(event.target.files ?? []); event.currentTarget.value = ""; if (files.length > 0) void addFiles(files); }} />
      <div className={`studio-body ${cropImage ? "is-cropping" : ""}`}>
        <ToolBar canCrop={cropTarget !== null} canUndo={snapshot.canUndo} canRedo={snapshot.canRedo} disabled={busy !== null || cropImage !== null}
          onText={addText} onImport={() => fileInput.current?.click()} onCrop={beginCrop} onUndo={() => travel("undo")} onRedo={() => travel("redo")}
          onControls={openControls} />
        <section className="workbench" aria-label="Label canvas">
          <CanvasBar size={document.size} pixelsPerDot={pixelsPerDot} view={view} zoom={zoom} guides={guides}
            onView={setView} onZoom={setZoom} onGuides={setGuides} />
          {documents.length > 1 && <PageStrip pageIndex={pageIndex} pageCount={documents.length} disabled={busy !== null}
            printAllDisabled={busy !== null || !printerReady || printBlocked} onPage={selectPage} onPrintAll={() => { void printRun.print(true); }} />}
          <div className="stage-wrap">
            <LabelCanvas document={document} draft={draftDocument} selectedId={selectedId} view={view} zoom={zoom} guides={guides}
            thermal={thermal.preview} cropping={cropImage !== null} locked={busy !== null}
            previousPage={documents[pageIndex - 1]} nextPage={documents[pageIndex + 1]}
            onPaper={setPaperNode} onSelect={selectElement} onMove={moveElement} onResize={resizeElement} onRotate={() => rotateImage(1)}
              onPage={delta => selectPage(pageIndex + delta)} onDropFiles={(files) => { void addFiles(files); }} onScale={setPixelsPerDot} />
            {toast && <div className="status-message" role="status">{toast}</div>}
          </div>
          {cropImage && paperNode && <CanvasCrop key={cropImage.id} image={cropImage} paper={paperNode} onCancel={() => setCropImage(null)} onApply={applyCrop} />}
        </section>
        <Inspector docked={docked} tab={tab} sections={sections} focusText={selectedText !== null} rootRef={inspector}
          onTab={(next) => { commitText(); setTab(next); }} onClose={closeSheet} />
      </div>
    </main>
  );
};

export default App;
