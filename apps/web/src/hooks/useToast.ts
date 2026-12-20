import { useCallback, useEffect, useRef, useState } from "react";

/** A short status line that clears itself. */
export function useToast(duration = 3000): [string, (message: string) => void] {
  const [message, setMessage] = useState("");
  const timer = useRef<number | undefined>(undefined);
  const show = useCallback((next: string) => {
    setMessage(next);
    if (timer.current !== undefined) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setMessage(""), duration);
  }, [duration]);
  useEffect(() => () => { if (timer.current !== undefined) window.clearTimeout(timer.current); }, []);
  return [message, show];
}
