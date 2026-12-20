import React from "react";
import type { LabelElement } from "@tls/core";
import { elementBounds, type Size } from "../lib/editorModel";
import { formatInches } from "../lib/labelMedia";
import { ImageSizeControl } from "./ImageSizeControl";

export const MIN_TEXT_SIZE = 16;
export const MAX_TEXT_SIZE = 240;
export const TEXT_SIZE_STEP = 6;

interface Props {
  selected: LabelElement | undefined;
  label: Size;
  disabled: boolean;
  /** Text as typed, which may be ahead of the document. */
  textDraft: string;
  textPending: boolean;
  scaleDraft: number | null;
  canPaste: boolean;
  onTextDraft(text: string): void;
  onTextCommit(): void;
  onTextDone(): void;
  onTextSize(fontSize: number): void;
  onCrop(): void;
  onFrame(fit: "contain" | "cover"): void;
  onRotate(direction: -1 | 1): void;
  onScaleDraft(percent: number): void;
  onScaleCommit(percent?: number): void;
  onCopy(): void;
  onPaste(): void;
  onDuplicate(): void;
  onDelete(): void;
}

/** Controls for the selected element. */
export function SelectionPanel(props: Props) {
  const { selected, label, disabled } = props;
  if (!selected) {
    return <div className="panel-stack">
      <p className="quiet-line">No selection</p>
      {props.canPaste && <button className="button" type="button" onClick={props.onPaste} disabled={disabled}>Paste</button>}
    </div>;
  }
  const bounds = elementBounds(selected);
  return <div className="panel-stack">
    {selected.type === "text" && <>
      <label className="field-label" htmlFor="selected-text">Label text</label>
      <textarea id="selected-text" placeholder="Type label text" value={props.textDraft} disabled={disabled}
        onChange={event => props.onTextDraft(event.target.value)} onBlur={props.onTextCommit}
        onKeyDown={(event) => { if ((event.metaKey || event.ctrlKey) && event.key === "Enter") props.onTextDone(); }} />
      <div className="field-row">
        <span className="field-label" id="text-size-label">Text size</span>
        <div className="stepper" role="group" aria-labelledby="text-size-label">
          <button className="button" type="button" aria-label="Decrease text size" disabled={disabled || (selected.fontSize ?? 24) <= MIN_TEXT_SIZE}
            onClick={() => props.onTextSize(Math.max(MIN_TEXT_SIZE, (selected.fontSize ?? 24) - TEXT_SIZE_STEP))}>−</button>
          <output className="readout" aria-live="polite">{selected.fontSize ?? 24} dots</output>
          <button className="button" type="button" aria-label="Increase text size" disabled={disabled || (selected.fontSize ?? 24) >= MAX_TEXT_SIZE}
            onClick={() => props.onTextSize(Math.min(MAX_TEXT_SIZE, (selected.fontSize ?? 24) + TEXT_SIZE_STEP))}>+</button>
        </div>
      </div>
      <button className="button button-primary" type="button" onClick={props.onTextDone}>Done</button>
      <p className="draft-flag" role="status" style={{ visibility: props.textPending ? "visible" : "hidden" }}>Not applied</p>
    </>}
    {selected.type === "image" && <>
      <button className="button button-primary" type="button" onClick={props.onCrop} disabled={disabled}>Crop image</button>
      <div className="field-group">
        <span className="field-label">Framing</span>
        <div className="button-grid">
          <button className="button" type="button" aria-pressed={selected.fit !== "cover"} disabled={disabled} onClick={() => props.onFrame("contain")}>{selected.crop ? "Fit crop" : "Fit whole"}</button>
          <button className="button" type="button" aria-pressed={selected.fit === "cover"} disabled={disabled} onClick={() => props.onFrame("cover")}>Fill label</button>
        </div>
      </div>
      <div className="field-group">
        <span className="field-label">Rotation <span className="readout">{selected.rotation ?? 0}°</span></span>
        <div className="button-grid">
          <button className="button" type="button" disabled={disabled} onClick={() => props.onRotate(-1)}>Rotate left</button>
          <button className="button" type="button" disabled={disabled} onClick={() => props.onRotate(1)}>Rotate right</button>
        </div>
      </div>
      <ImageSizeControl image={selected} label={label} draft={props.scaleDraft} disabled={disabled}
        onDraft={props.onScaleDraft} onCommit={props.onScaleCommit} />
    </>}
    <dl className="facts">
      <div><dt>Position</dt><dd>{formatInches(bounds.x)}, {formatInches(bounds.y)} in</dd></div>
      <div><dt>Frame</dt><dd>{formatInches(bounds.width)} × {formatInches(bounds.height)} in</dd></div>
    </dl>
    <div className="button-grid is-four">
      <button className="button button-quiet" type="button" onClick={props.onCopy}>Copy</button>
      <button className="button button-quiet" type="button" onClick={props.onPaste} disabled={disabled}>Paste</button>
      <button className="button button-quiet" type="button" onClick={props.onDuplicate} disabled={disabled}>Duplicate</button>
      <button className="button button-danger" type="button" onClick={props.onDelete} disabled={disabled}>Delete</button>
    </div>
  </div>;
}
