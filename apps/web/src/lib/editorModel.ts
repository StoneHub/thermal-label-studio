import type {
  LabelDocument,
  LabelElement,
  LabelImageElement,
  WorkspaceCommand,
} from "@tls/core";
import { fitArtworkWithin } from "./artworkImport";
import { LABEL_DOTS_PER_INCH } from "./labelMedia";

export interface Point {
  x: number;
  y: number;
}

export interface ElementGeometry {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface ResizeCorner {
  x: -1 | 1;
  y: -1 | 1;
}

export interface Size {
  width: number;
  height: number;
}

export const initialDocument: LabelDocument = {
  schemaVersion: 1,
  id: "doc-current-label",
  name: "Untitled label",
  revision: 0,
  size: { width: 800, height: 1200 },
  elements: [],
};

export const withElementGeometry = (
  document: LabelDocument,
  elementId: string,
  geometry: Partial<ElementGeometry>,
): LabelDocument => ({
  ...document,
  elements: document.elements.map((element): LabelElement => element.id === elementId
    ? { ...element, ...geometry }
    : element),
});

const rotate = (point: Point, radians: number): Point => ({
  x: point.x * Math.cos(radians) - point.y * Math.sin(radians),
  y: point.x * Math.sin(radians) + point.y * Math.cos(radians),
});

const clamp = (value: number, minimum: number, maximum: number): number => (
  Math.min(Math.max(value, minimum), maximum)
);

export const frameImageToLabel = (
  image: LabelImageElement,
  label: Size,
): ElementGeometry => {
  const quarterTurn = (image.rotation ?? 0) % 180 !== 0;
  const width = quarterTurn ? label.height : label.width;
  const height = quarterTurn ? label.width : label.height;
  return {
    x: Math.round((label.width - width) / 2),
    y: Math.round((label.height - height) / 2),
    width,
    height,
  };
};

export const constrainImageGeometry = (
  geometry: ElementGeometry,
  rotation: number,
  label: Size,
): ElementGeometry => {
  const quarterTurn = rotation % 180 !== 0;
  const visualWidth = quarterTurn ? geometry.height : geometry.width;
  const visualHeight = quarterTurn ? geometry.width : geometry.height;
  const scale = Math.min(1, label.width / visualWidth, label.height / visualHeight);
  const width = Math.round(geometry.width * scale);
  const height = Math.round(geometry.height * scale);
  const constrainedVisualWidth = quarterTurn ? height : width;
  const constrainedVisualHeight = quarterTurn ? width : height;
  const centerX = clamp(
    geometry.x + geometry.width / 2,
    constrainedVisualWidth / 2,
    label.width - constrainedVisualWidth / 2,
  );
  const centerY = clamp(
    geometry.y + geometry.height / 2,
    constrainedVisualHeight / 2,
    label.height - constrainedVisualHeight / 2,
  );
  return {
    x: Math.round(centerX - width / 2),
    y: Math.round(centerY - height / 2),
    width,
    height,
  };
};

export const resizeImageFromCorner = (
  image: LabelImageElement,
  corner: ResizeCorner,
  pointer: Point,
  label?: Size,
): ElementGeometry => {
  const radians = ((image.rotation ?? 0) * Math.PI) / 180;
  const center = {
    x: image.x + image.width / 2,
    y: image.y + image.height / 2,
  };
  const oppositeFromCenter = rotate({
    x: -corner.x * image.width / 2,
    y: -corner.y * image.height / 2,
  }, radians);
  const opposite = {
    x: center.x + oppositeFromCenter.x,
    y: center.y + oppositeFromCenter.y,
  };
  const pointerFromOpposite = rotate({
    x: pointer.x - opposite.x,
    y: pointer.y - opposite.y,
  }, -radians);
  const diagonal = {
    x: corner.x * image.width,
    y: corner.y * image.height,
  };
  const projectedScale = (
    pointerFromOpposite.x * diagonal.x + pointerFromOpposite.y * diagonal.y
  ) / (image.width ** 2 + image.height ** 2);
  const minimumScale = Math.max(40 / image.width, 40 / image.height);
  const scale = Math.max(minimumScale, projectedScale);
  const width = Math.round(image.width * scale);
  const height = Math.round(image.height * scale);
  const nextCenterFromOpposite = rotate({
    x: corner.x * width / 2,
    y: corner.y * height / 2,
  }, radians);
  const nextCenter = {
    x: opposite.x + nextCenterFromOpposite.x,
    y: opposite.y + nextCenterFromOpposite.y,
  };

  const geometry = {
    x: Math.round(nextCenter.x - width / 2),
    y: Math.round(nextCenter.y - height / 2),
    width,
    height,
  };
  return label
    ? constrainImageGeometry(geometry, image.rotation ?? 0, label)
    : geometry;
};

export const MIN_IMAGE_SCALE_PERCENT = 10;
/** Default scale for imported raster images so all edges keep a printable margin. */
export const DEFAULT_IMAGE_IMPORT_SCALE_PERCENT = 90;

/**
 * Place a newly imported raster image whole inside the label with a printable
 * margin so edge-critical artwork (such as QR codes) is never clipped on import.
 */
export const placeImportedImage = (
  artwork: Size,
  label: Size,
  scalePercent = DEFAULT_IMAGE_IMPORT_SCALE_PERCENT,
): ElementGeometry & { fit: "contain" } => {
  const ratio = clamp(
    Number.isFinite(scalePercent) ? scalePercent : DEFAULT_IMAGE_IMPORT_SCALE_PERCENT,
    MIN_IMAGE_SCALE_PERCENT,
    100,
  ) / 100;
  const insetX = (label.width * (1 - ratio)) / 2;
  const insetY = (label.height * (1 - ratio)) / 2;
  const placed = fitArtworkWithin(artwork, label, {
    top: insetY,
    right: insetX,
    bottom: insetY,
    left: insetX,
  });
  const width = Math.min(label.width, Math.max(1, Math.round(placed.width)));
  const height = Math.min(label.height, Math.max(1, Math.round(placed.height)));
  return {
    x: Math.round((label.width - width) / 2),
    y: Math.round((label.height - height) / 2),
    width,
    height,
    fit: "contain",
  };
};

/** How much the image box could grow, keeping its shape, before it reaches a label edge. */
const growthToFill = (image: LabelImageElement, label: Size): number => {
  const quarterTurn = (image.rotation ?? 0) % 180 !== 0;
  const visualWidth = quarterTurn ? image.height : image.width;
  const visualHeight = quarterTurn ? image.width : image.height;
  return Math.min(label.width / visualWidth, label.height / visualHeight);
};

/** Current image size as a percentage of the largest size that fits the label. */
export const imageScalePercent = (image: LabelImageElement, label: Size): number => (
  Math.min(100, Math.round(100 / growthToFill(image, label)))
);

/**
 * Resize an image about its centre to a percentage of the largest size that
 * fits the label, keeping the box's own shape (and so the content's size
 * within it). 100% touches the label edges, so a tight crop prints as large
 * as the label allows.
 */
export const scaleImageToPercent = (
  image: LabelImageElement,
  label: Size,
  percent: number,
): ElementGeometry => {
  const ratio = clamp(Number.isFinite(percent) ? percent : 100, MIN_IMAGE_SCALE_PERCENT, 100) / 100;
  const factor = growthToFill(image, label) * ratio;
  const width = Math.max(1, Math.round(image.width * factor));
  const height = Math.max(1, Math.round(image.height * factor));
  const centerX = image.x + image.width / 2;
  const centerY = image.y + image.height / 2;
  return constrainImageGeometry({
    x: Math.round(centerX - width / 2),
    y: Math.round(centerY - height / 2),
    width,
    height,
  }, image.rotation ?? 0, label);
};

/**
 * Printed size of a cropped image's kept pixels, in inches, as the label shows
 * it. Returns null when the source size is unknown (an uncropped image).
 */
export const printedCropSize = (image: LabelImageElement): Size | null => {
  const crop = image.crop;
  if (!crop || crop.width <= 0 || crop.height <= 0) return null;
  const fit = image.fit === "cover" ? Math.max : Math.min;
  const scale = fit(image.width / crop.width, image.height / crop.height);
  const width = Math.min(image.width, crop.width * scale) / LABEL_DOTS_PER_INCH;
  const height = Math.min(image.height, crop.height * scale) / LABEL_DOTS_PER_INCH;
  return (image.rotation ?? 0) % 180 === 0 ? { width, height } : { width: height, height: width };
};

/** Where an element sits on the label once its quarter turn is applied. */
export const elementBounds = (element: LabelElement): ElementGeometry => {
  const sideways = element.type === "image" && (element.rotation ?? 0) % 180 !== 0;
  if (!sideways) return { x: element.x, y: element.y, width: element.width, height: element.height };
  return {
    x: element.x + (element.width - element.height) / 2,
    y: element.y + (element.height - element.width) / 2,
    width: element.height,
    height: element.width,
  };
};

/** Move an element by a few dots. Images stay on the label; text and rectangles move freely. */
export const nudgeElement = (element: LabelElement, dx: number, dy: number, label: Size): Point => {
  if (element.type !== "image") return { x: element.x + dx, y: element.y + dy };
  const moved = constrainImageGeometry({ x: element.x + dx, y: element.y + dy, width: element.width, height: element.height },
    element.rotation ?? 0, label);
  return { x: moved.x, y: moved.y };
};

const PASTE_OFFSET = 20;

/**
 * The command that pastes a copied element into a document under a new id.
 * It lands where it was copied from, stepping aside while that spot is taken,
 * so pasting onto another page keeps the position and pasting twice does not stack.
 */
export const pasteCommand = (copied: LabelElement, document: LabelDocument, newId: string): WorkspaceCommand => {
  let { x, y } = copied;
  while (document.elements.some(element => element.x === x && element.y === y)) {
    x += PASTE_OFFSET;
    y += PASTE_OFFSET;
  }
  if (copied.type === "image") {
    const placed = constrainImageGeometry({ x, y, width: copied.width, height: copied.height }, copied.rotation ?? 0, document.size);
    return { type: "add-image", documentId: document.id, element: { ...copied, ...placed, id: newId } };
  }
  if (copied.type === "text") return { type: "add-text", documentId: document.id, element: { ...copied, x, y, id: newId } };
  return { type: "add-rectangle", documentId: document.id, element: { ...copied, x, y, id: newId } };
};
