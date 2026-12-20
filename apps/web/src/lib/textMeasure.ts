import {
  measureLabelText,
  renderLabelDocument,
  wrapLabelText,
  type LabelDocument,
  type LabelTextElement,
  type LabelTextMeasure,
  type RenderArtifact,
} from "@tls/core";

let context: CanvasRenderingContext2D | null | undefined;

/** Measure with the browser's own fonts so the editor wraps text exactly as it prints. */
export const browserTextMeasure: LabelTextMeasure = (value, fontSize, fontWeight = 400, letterSpacing = 0, fontFamily = "Arial, sans-serif") => {
  if (typeof window === "undefined") return measureLabelText(value, fontSize, fontWeight, letterSpacing, fontFamily);
  if (context === undefined) context = window.document.createElement("canvas").getContext("2d");
  if (!context) return measureLabelText(value, fontSize, fontWeight, letterSpacing, fontFamily);
  context.font = `${fontWeight} ${fontSize}px ${fontFamily}`;
  return context.measureText(value).width + Math.max(0, value.length - 1) * letterSpacing;
};

/** Height of a text element once `text` is wrapped to its width. */
export function textHeightFor(element: LabelTextElement, text: string = element.text): number {
  const fontSize = element.fontSize ?? 24;
  const lines = wrapLabelText(text, element.width, fontSize, element.fontWeight ?? 400, element.letterSpacing ?? 0,
    element.fontFamily ?? "Arial, sans-serif", browserTextMeasure);
  return Math.max(1, Math.ceil(lines.length * fontSize * (element.lineHeight ?? 1.2)));
}

/** True when any text runs past the bottom edge of the print zone. */
export const textOverflows = (document: LabelDocument): boolean => document.elements.some(
  element => element.type === "text" && element.y + textHeightFor(element) > document.size.height);

export const renderForBrowser = (document: LabelDocument): RenderArtifact => (
  renderLabelDocument(document, { measureText: browserTextMeasure }));
