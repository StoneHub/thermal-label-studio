import { useState, useSyncExternalStore } from "react";
import { initialDocument } from "../lib/editorModel";
import { createStudioStore, type StudioSnapshot, type StudioStore } from "../state/studioStore";

/** This browser tab's editor session and its current snapshot. */
export function useStudio(): [StudioSnapshot, StudioStore] {
  const [store] = useState(() => createStudioStore(initialDocument));
  return [useSyncExternalStore(store.subscribe, store.getSnapshot), store];
}
