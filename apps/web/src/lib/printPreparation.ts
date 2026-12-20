import type { LabelDocument, RenderArtifact } from "@tls/core";
import { bakeImageCrops } from "./printCrop";
import { monochromePixels, prepareLabelPrintIntent, rasterizeArtifact, type LabelPrintIntent } from "./printIntent";
import { renderForBrowser, textOverflows } from "./textMeasure";

/** The RenderArtifact a printer would receive: crops baked to their kept pixels, text wrapped by the browser. */
export async function renderPrintArtifact(document: LabelDocument): Promise<RenderArtifact> {
  return renderForBrowser(await bakeImageCrops(document));
}

export async function prepareDocumentPrintIntent(document: LabelDocument): Promise<LabelPrintIntent> {
  return prepareLabelPrintIntent(await renderPrintArtifact(document));
}

export interface ThermalPreview {
  readonly width: number;
  readonly height: number;
  /** Opaque black-or-white RGBA, one pixel per printed dot. */
  readonly pixels: Uint8ClampedArray;
  readonly blackPixelCount: number;
}

/** The exact one-bit dots a PrintIntent for this document would carry. */
export async function renderThermalPreview(document: LabelDocument): Promise<ThermalPreview> {
  const artifact = await renderPrintArtifact(document);
  const rgba = await rasterizeArtifact(artifact);
  return { width: artifact.width, height: artifact.height, ...monochromePixels(rgba, artifact.width, artifact.height) };
}

export type PrintIssue = "empty" | "overflow";

/** Why a LabelDocument cannot become a PrintIntent yet, if anything. */
export function documentPrintIssue(document: LabelDocument): PrintIssue | null {
  if (document.elements.length === 0) return "empty";
  return textOverflows(document) ? "overflow" : null;
}
