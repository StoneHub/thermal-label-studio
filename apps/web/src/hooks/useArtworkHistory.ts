import { useCallback, useEffect, useRef, useState } from "react";
import { listArtworkHistory, loadArtworkSource, saveArtworkSource, type ArtworkHistoryItem } from "../lib/artworkHistory";

export interface ArtworkHistory {
  readonly items: readonly ArtworkHistoryItem[];
  readonly loadingId: string | null;
  /** Save an imported original to the print node's upload store. */
  remember(file: File): Promise<void>;
  /** Fetch an original back as a file. Returns null while another one is loading. */
  open(item: ArtworkHistoryItem): Promise<File | null>;
}

/** Originals kept by the print node. People and MCP agents share this one store. */
export function useArtworkHistory(onUnavailable: () => void): ArtworkHistory {
  const [items, setItems] = useState<ArtworkHistoryItem[]>([]);
  const [loadingId, setLoadingId] = useState<string | null>(null);
  const unavailable = useRef(onUnavailable);
  unavailable.current = onUnavailable;
  // The list loads once, when the editor opens.
  useEffect(() => {
    let active = true;
    void listArtworkHistory()
      .then(found => { if (active) setItems(found); })
      .catch(() => { if (active) unavailable.current(); });
    return () => { active = false; };
  }, []);
  const remember = useCallback(async (file: File) => {
    const saved = await saveArtworkSource(file);
    setItems(current => [saved, ...current.filter(item => item.id !== saved.id)]);
  }, []);
  const open = useCallback(async (item: ArtworkHistoryItem) => {
    if (loadingId) return null;
    setLoadingId(item.id);
    try { return await loadArtworkSource(item); } finally { setLoadingId(null); }
  }, [loadingId]);
  return { items, loadingId, remember, open };
}
