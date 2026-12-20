import { useCallback, useEffect, useState } from "react";
import { readPrinterStatus, type PrinterStatus } from "../lib/printerStatus";

export interface PrinterState {
  /** Null until the first check returns. */
  readonly status: PrinterStatus | null;
  /** True when this address answered as the label print node. */
  readonly nodeReachable: boolean;
  readonly checking: boolean;
  refresh(): Promise<PrinterStatus>;
}

/** Readiness of the fixed PrinterProfile's print node. Checked on open and on demand, never polled. */
export function usePrinter(): PrinterState {
  const [status, setStatus] = useState<PrinterStatus | null>(null);
  const [nodeReachable, setNodeReachable] = useState(false);
  const [checking, setChecking] = useState(false);
  const refresh = useCallback(async () => {
    setChecking(true);
    try {
      const next = await readPrinterStatus();
      setStatus(next);
      setNodeReachable(true);
      return next;
    } catch (error) {
      const next = { ready: false, detail: error instanceof Error ? error.message : "Cannot reach the Pi." };
      setStatus(next);
      setNodeReachable(false);
      return next;
    } finally {
      setChecking(false);
    }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);
  return { status, nodeReachable, checking, refresh };
}
