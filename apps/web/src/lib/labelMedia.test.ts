import { describe, expect, it } from "vitest";
import { describeMedia, insideSafeZone, rulerTicks, safeZone, SAFE_MARGIN_DOTS, LABEL_DOTS_PER_INCH } from "./labelMedia";

const zone = { width: 800, height: 1200 };

describe("labelMedia", () => {
  it("describes the print zone in millimetres, inches and dots", () => {
    expect(describeMedia(zone)).toEqual({
      mm: "100 × 150 mm", inches: "3.94 × 5.91 in", dots: "800 × 1200 dots", dpi: "203 dpi",
    });
  });

  it("insets the safe zone by 3 mm on every edge", () => {
    expect(SAFE_MARGIN_DOTS).toBe(24);
    expect(safeZone(zone)).toEqual({ x: 24, y: 24, width: 752, height: 1152 });
  });

  it("reports whether a box stays inside the safe zone", () => {
    expect(insideSafeZone({ x: 24, y: 24, width: 752, height: 1152 }, zone)).toBe(true);
    expect(insideSafeZone({ x: 0, y: 0, width: 800, height: 1200 }, zone)).toBe(false);
    expect(insideSafeZone({ x: 40, y: 240, width: 720, height: 720 }, zone)).toBe(true);
  });

  it("places a numbered tick on each whole inch and stops at the edge", () => {
    const ticks = rulerTicks(zone.width);
    const inches = ticks.filter(tick => tick.kind === "inch");
    expect(inches.map(tick => tick.label)).toEqual(["0", "1", "2", "3"]);
    expect(inches[1].position).toBeCloseTo(LABEL_DOTS_PER_INCH);
    expect(ticks.at(-1)!.position).toBeLessThanOrEqual(zone.width);
    expect(ticks).toHaveLength(32);
    expect(ticks[4].kind).toBe("half");
    expect(ticks[2].kind).toBe("quarter");
    expect(ticks[1].kind).toBe("eighth");
  });
});
