// The canonical LabelDocument model, Workspace edits, and the SVG RenderArtifact.

export {
  LABEL_DOCUMENT_SCHEMA_VERSION,
  WorkspaceError,
  createLabelWorkspace,
} from "./workspace.js";
export type {
  AddImageCommand,
  AddRectangleCommand,
  AddTextCommand,
  CreateDocumentCommand,
  DuplicateElementCommand,
  LabelDocument,
  LabelDocumentSize,
  LabelElement,
  LabelImageElement,
  LabelImageCrop,
  LabelRectangleElement,
  LabelTextElement,
  LabelWorkspace,
  MoveElementCommand,
  NewLabelDocument,
  RemoveElementCommand,
  ResizeElementCommand,
  RenameDocumentCommand,
  UpdateTextCommand,
  UpdateImageCommand,
  WorkspaceChange,
  WorkspaceCommand,
} from "./workspace.js";
export { renderLabelDocument } from "./renderer.js";
export type { RenderArtifact, RenderOptions } from "./renderer.js";
export { measureLabelText, wrapLabelText } from "./textWrap.js";
export type { LabelTextMeasure } from "./textWrap.js";
