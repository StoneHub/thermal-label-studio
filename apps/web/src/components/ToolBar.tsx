import React from "react";
import { Icon, type IconName } from "./icons";

interface Tool { id: string; label: string; icon: IconName; onClick(): void; disabled?: boolean; title?: string; phoneOnly?: boolean }

interface Props {
  canCrop: boolean;
  canUndo: boolean;
  canRedo: boolean;
  disabled: boolean;
  onText(): void;
  onImport(): void;
  onCrop(): void;
  onUndo(): void;
  onRedo(): void;
  onControls(): void;
}

/** The everyday tools: a rail beside the canvas on wide screens, a bar under it on phones. */
export function ToolBar(props: Props) {
  const tools: Tool[] = [
    { id: "text", label: "Text", icon: "text", onClick: props.onText },
    { id: "import", label: "Import", icon: "import", onClick: props.onImport },
    { id: "crop", label: "Crop", icon: "crop", onClick: props.onCrop, disabled: !props.canCrop || props.disabled,
      title: props.canCrop ? undefined : "Select an image to crop" },
    { id: "undo", label: "Undo", icon: "undo", onClick: props.onUndo, disabled: !props.canUndo || props.disabled },
    { id: "redo", label: "Redo", icon: "redo", onClick: props.onRedo, disabled: !props.canRedo || props.disabled },
    { id: "controls", label: "Controls", icon: "controls", onClick: props.onControls, phoneOnly: true },
  ];
  return <div className="tool-bar" role="toolbar" aria-label="Label tools">
    {tools.map(tool => <button key={tool.id} type="button" className={`tool ${tool.phoneOnly ? "is-phone-only" : ""}`}
      onClick={tool.onClick} disabled={tool.disabled} title={tool.title}><Icon name={tool.icon} /><span>{tool.label}</span></button>)}
  </div>;
}
