import { useCallback, useState } from "react";
import { submitPrintBatch } from "../lib/printBatch";
import { submitLabelPrintIntent, type LabelPrintIntent, type TransportReceipt } from "../lib/printIntent";
import { documentPrintIssue, prepareDocumentPrintIntent } from "../lib/printPreparation";
import type { PrinterStatus } from "../lib/printerStatus";
import type { StudioStore } from "../state/studioStore";

/** What the print node said about the most recent run. Evidence of delivery, not of a printed label. */
export interface PrintOutcome {
  readonly accepted: number;
  readonly total: number;
  readonly stopped: boolean;
  /** The last TransportReceipt received, if any. */
  readonly receipt: TransportReceipt | null;
  /** The last PrintIntent sent. */
  readonly intent: Pick<LabelPrintIntent, "taskId" | "maxAttempts" | "printerProfileId"> & { readonly sha256: string; readonly blackPixelCount: number };
}

export interface PrintRun {
  readonly message: string;
  readonly outcome: PrintOutcome | null;
  /** Prepare and send the current page, or every page. Each PrintIntent is sent once and never retried. */
  print(all?: boolean): Promise<void>;
  dismiss(): void;
}

interface Options {
  store: StudioStore;
  refreshPrinter(): Promise<PrinterStatus>;
  /** A reason the editor is not ready to print, such as unapplied text. */
  blockedReason(): string | null;
}

export function usePrintRun({ store, refreshPrinter, blockedReason }: Options): PrintRun {
  const [message, setMessage] = useState("");
  const [outcome, setOutcome] = useState<PrintOutcome | null>(null);

  const print = useCallback(async (all = false) => {
    const snapshot = store.getSnapshot();
    if (snapshot.busy || snapshot.document.elements.length === 0) return;
    const blocked = blockedReason();
    if (blocked) { setMessage(blocked); return; }
    if (all && !window.confirm(`Print all ${snapshot.documents.length} pages, one label per page, in order?`)) return;
    const documents = all ? snapshot.documents : [snapshot.document];
    for (const [index, document] of documents.entries()) {
      if (documentPrintIssue(document)) {
        setMessage(`Page ${all ? index + 1 : snapshot.pageIndex + 1} is empty or has overflowing text. Fix it before printing.`);
        return;
      }
    }
    store.setBusy("printing");
    setMessage("Checking printer…");
    const receipts: TransportReceipt[] = [];
    let last: LabelPrintIntent | undefined;
    try {
      const readiness = await refreshPrinter();
      if (!readiness.ready) throw new Error(readiness.detail);
      // Prepare the complete snapshot before sending any page. A blank or invalid
      // later page must not produce a partially submitted batch.
      setMessage(`Preparing ${documents.length} label(s)…`);
      const intents: LabelPrintIntent[] = [];
      for (const document of documents) intents.push(await prepareDocumentPrintIntent(document));
      const count = await submitPrintBatch(intents, async (intent) => {
        last = intent;
        const receipt = await submitLabelPrintIntent(intent);
        receipts.push(receipt);
        return receipt;
      }, index => setMessage(`Sending label ${index} of ${intents.length}…`));
      setMessage(`${count} label(s) accepted by the print node. Check the physical labels before reprinting.`);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "The print result is unknown. Check the printer before printing again.");
    } finally {
      if (last) {
        setOutcome({
          accepted: receipts.length, total: documents.length, stopped: receipts.length < documents.length,
          receipt: receipts.at(-1) ?? null,
          intent: { taskId: last.taskId, maxAttempts: last.maxAttempts, printerProfileId: last.printerProfileId,
            sha256: last.artifact.sha256, blackPixelCount: last.artifact.blackPixelCount },
        });
      }
      store.setBusy(null);
    }
  }, [blockedReason, refreshPrinter, store]);

  return { message, outcome, print, dismiss: useCallback(() => setMessage(""), []) };
}
