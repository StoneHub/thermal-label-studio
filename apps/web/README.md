# @tls/web

The human label editor: a static React + Vite app with no server of its own. The production build uses relative assets and system fonts, so the Pi print node serves it as plain files.

## Layout

- `src/App.tsx` composes the studio and owns the gestures that span components (text drafts, import, crop, shortcuts).
- `src/state/studioStore.ts` is the browser editor session: the pages (one `LabelDocument` each, with its own 40-step history), the selection, the clipboard and the busy lock. It is framework-free and unit-tested; `hooks/useStudio.ts` subscribes React to it.
- `src/hooks/` holds one concern each: printer readiness, the print run, uploads, the thermal preview, the toast.
- `src/components/` holds the screen: `TopBar`, `ToolBar`, `CanvasBar`, `PageStrip`, `LabelCanvas` (print zone, rulers, drag/resize/turn), `CanvasCrop`, and the `Inspector` with its `SelectionPanel`, `LayerList`, `UploadList` and `PrintIntentPanel`.
- `src/lib/` holds the pure rules: label media and rulers (`labelMedia`), element geometry (`editorModel`), import, crop detection, and `PrintIntent` preparation (`printPreparation`, `printIntent`).

The Thermal preview and the printed bitmap come from the same code path (`printPreparation` → `printIntent`), and `e2e/studio.spec.ts` checks they match bit for bit.

## Commands

```bash
pnpm --filter @tls/web dev
pnpm --filter @tls/web build
```
