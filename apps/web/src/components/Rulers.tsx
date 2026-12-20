import React, { useMemo } from "react";
import { rulerTicks, type DotSize } from "../lib/labelMedia";

/** Inch rulers along the top and left edges of the print zone. */
export const Rulers = React.memo(function Rulers({ size }: { size: DotSize }) {
  const across = useMemo(() => rulerTicks(size.width), [size.width]);
  const down = useMemo(() => rulerTicks(size.height), [size.height]);
  return <>
    <div className="ruler ruler-top" aria-hidden="true">
      {across.map(tick => <i key={tick.position} className={`tick tick-${tick.kind}`} style={{ left: `${tick.position / size.width * 100}%` }}>
        {tick.label !== undefined && <b>{tick.label}</b>}</i>)}
    </div>
    <div className="ruler ruler-left" aria-hidden="true">
      {down.map(tick => <i key={tick.position} className={`tick tick-${tick.kind}`} style={{ top: `${tick.position / size.height * 100}%` }}>
        {tick.label !== undefined && <b>{tick.label}</b>}</i>)}
    </div>
    <span className="ruler-unit" aria-hidden="true">in</span>
  </>;
});
