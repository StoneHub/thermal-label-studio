import React from "react";

const PATHS = {
  text: <path d="M5 6V4h14v2M12 4v16M9 20h6" />,
  import: <path d="M12 3v11m0 0-4-4m4 4 4-4M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3" />,
  crop: <path d="M7 2v15h15M2 7h15v15" />,
  undo: <path d="M9 7 4 12l5 5M4 12h10a6 6 0 0 1 0 12h-1" transform="translate(0 -3)" />,
  redo: <path d="m15 7 5 5-5 5m5-5H10a6 6 0 0 0 0 12h1" transform="translate(0 -3)" />,
  controls: <path d="M4 7h9m4 0h3M4 17h3m4 0h9M15 4v6M9 14v6" />,
  rotate: <path d="M20 11a8 8 0 1 0-2.3 6.6M20 4v7h-7" />,
  find: <path d="M4 8V5a1 1 0 0 1 1-1h3m8 0h3a1 1 0 0 1 1 1v3m0 8v3a1 1 0 0 1-1 1h-3M8 20H5a1 1 0 0 1-1-1v-3M8 9v6m3-6v6m3-6v6m2.500-6v6" />,
  previous: <path d="m14 6-6 6 6 6" />,
  next: <path d="m10 6 6 6-6 6" />,
} as const;

export type IconName = keyof typeof PATHS;

/** A 24-unit stroke icon. Decorative: the control it sits in carries the name. */
export function Icon({ name, size = 18 }: { name: IconName; size?: number }) {
  return <svg className="icon" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">{PATHS[name]}</svg>;
}
