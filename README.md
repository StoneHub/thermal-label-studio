# Thermal Label Studio

Thermal Label Studio is a local label editor for people and software agents. The web app supports direct canvas editing, while the MCP adapter exposes the same document and rendering core to other software.

Printer discovery and delivery belong to Fleet. The web app can prepare one fixed `PrintIntent` for Fleet's Phomemo PM-241-BT adapter. This repository does not open raw printer sockets or claim that a physical label printed.

## Current slice

- `packages/core`: canonical `LabelDocument`, Workspace edits, and SVG `RenderArtifact` generation
- `apps/mcp`: local stdio tools for creating, editing, and previewing labels
- `apps/web`: static, canvas-first human editor. The label sits in a ruled print zone drawn one unit per printed dot, with a Thermal preview of the exact one-bit dots that print. Direct drag, resize and quarter-turn rotation, visual crop with one-tap **Find label or QR**, a Size control, element copy/paste (across PDF pages too), image or PDF import, and one-attempt `PrintIntent` preparation
- `services/pi-print-node`: lightweight Python Raspberry Pi receiver, Streamable HTTP MCP endpoint (`/mcp`), bounded Phomemo PM-241-BT / OctoPrint adapter, and deploy script (`scripts/deploy-pi-label-studio.sh`) — see [services/pi-print-node/README.md](services/pi-print-node/README.md)

- `packages/templates`: label template JSON packs (data only)

The old Konva editor and Express app are retired; they remain in Git history only.

### Sessions

Each adapter keeps its own in-memory session, and the editor says so on screen:

| Session | Lives in | Shares |
| --- | --- | --- |
| Browser editor | This browser tab, memory only | Uploads on the print node, the printer |
| Local MCP (`apps/mcp`) | The MCP process | Nothing |
| Pi MCP (`/mcp`) | The print node process | Uploads on the print node, the printer |

MCP edits do not appear in the web editor, and the reverse. The only shared surfaces are the print node's upload store and the printer itself.

## Run the label editor

```bash
pnpm install
pnpm dev
```

Open `http://localhost:5173`.

The production web build uses relative assets and system fonts. It can be served as static files by the Pi print node without running Node.js on the Pi.

## Editing and printing

- The canvas is the print zone: 100 × 150 mm, 800 × 1200 dots at 203 dpi, with inch rulers and a dashed 3 mm safe-margin guide (**Guides** hides it). **Thermal** shows the exact one-bit dots a `PrintIntent` would carry; **Design** shows the artwork before thresholding. **Fit** scales the label to the window and **1:1** draws it at physical size.
- Drag an element to move it, drag an image's corner handles to resize it, and use the turn handle for a quarter turn. Arrow keys nudge the selection one dot (ten with Shift). Ctrl/Cmd+C, Ctrl/Cmd+V and Ctrl/Cmd+D copy, paste and duplicate; a copied element can be pasted onto another PDF page.
- On a wide screen the inspector (Selection, Layers, Uploads, Print intent) is docked beside the canvas. On a phone the same sections open as a sheet from **Controls**.
- To cut the shipping label out of a return PDF, choose Crop, then **Find label or QR**. It boxes the block of the page around the label's bar codes (staying inside dashed cut lines) and turns it upright using the direction the bar codes read. PDF pages import at 216 dpi, just above the printer's 203 dpi, so the bars print at full sharpness.
- To blow up a QR code from a screenshot, choose Crop, then Find label or QR. With no bar codes on the page it finds the QR code, and the crop keeps the white quiet zone scanners need, and Use crop scales it to the largest size the label allows. Controls → Size shrinks it again (the panel shows the printed size in inches).

- Undo and redo up to 40 edits using the toolbar or Ctrl/Cmd+Z and Ctrl/Cmd+Shift+Z. Framing and rotation each count as one edit. Edit history lasts for the current browser session.
- **Print intent** lists what will be sent (PrinterProfile, bitmap, media, one attempt, ink coverage), the readiness checks, and the last `TransportReceipt`. The editor checks the fixed Pi adapter when it opens; use **Refresh status** after reconnecting the Pi or printer. Printing checks readiness again before preparing a label.
- Print results remain visible until dismissed, including on phones. An interrupted request is never retried automatically; check the printer before submitting again. A `TransportReceipt` proves the print node accepted the bitmap, not that a label printed.
- The standalone development server supports editing. Printing and saved uploads require Fleet's Pi service at the same origin.

## Run the MCP adapter

```bash
pnpm dev:mcp
```

See `apps/mcp/README.md` for local client configuration and current boundaries.

## Verification

```bash
pnpm build
pnpm typecheck
pnpm test
pnpm exec playwright test   # browser flows, phone and wide screen, all requests mocked
```

## Domain and agent instructions

- `CONTEXT.md` owns domain terms.
- `AGENTS.md` points agents to the GitHub issue workflow, triage labels, and domain rules.
- `docs/adr/` is reserved for decisions that meet the repository's ADR threshold.

## Legacy reference

- `PLAN.md` describes the retired OFFNOVA and OpenClaw direction.
- `RELEASE_NOTES_V1_DRAFT.md` describes the pre-rewrite editor.

## License

MIT. See [LICENSE](./LICENSE).

### Multi-page PDF labels

Importing a PDF creates one editable label per page, in PDF order. Use Previous,
Next, or the neighboring-page previews to select a page; the page controls also
support a horizontal swipe. Edits and undo history stay with each page. Importing
another PDF appends its pages, preserving work already in the workspace (an empty
initial placeholder is replaced).

**Print this page** is the default action. **Print all pages…** is an explicit,
confirmed action that prepares all pages before sending one guarded PrintIntent
per page in order. A rejected or uncertain result stops the sequence without
retrying; the message reports earlier accepted labels and the page where it
stopped. Inspect the printer before reprinting a possibly accepted page.

Imported artwork defaults to **Fill label** (centered crop); **Fit whole** remains
available in Controls when the entire source must be visible. Review borders,
barcodes, and addresses before printing. Imports allow at most 50 PDF pages,
32 MiB source size, and bounded raster memory; split larger documents first.

### Crop a shipping label out of a page

Choose **Crop** in the tool bar (or **Crop image** in the inspector). With one image
on the page, no selection is needed. Cropping happens right on the label canvas:
it shows the whole original page, even if the editor was using Fill label, and
the crop tools sit under the canvas until the crop is used or cancelled.

1. Drag a box around the shipping label, leaving its barcodes and white margins intact.
2. Drag the box to move it or use its edge/corner handles to adjust it. Fine-tune
   with numbers or keyboard arrows if preferred. Shaded content is removed.
3. **Find label or QR** boxes the shipping label and turns it upright for you (or boxes a QR code with its quiet zone). Use **Rotate** if a label still reads sideways; the picture turns on the canvas right away, so you see it before **Use crop**.
4. Choose **Use crop**. The whole selected area fits on the label without another
   automatic crop. Review it before printing.

Cancel (or Escape) leaves the label unchanged. Reset removes the crop when
applied. The original remains intact; reopen Crop to adjust it, or Undo the
entire crop/rotation change in one step. Crops belong to their individual pages.

### Mobile browser regression checks

`pnpm exec playwright install chromium` then `pnpm exec playwright test` runs the
synthetic three-page PDF flows on a phone-sized Chromium viewport. All print-node
requests are mocked and all non-local requests are blocked; no physical printer
or user documents are used. Tests cover page peeks/navigation, Fill label,
selected-page printing, cancel/all, duplicate guards, and stopping a failed batch.

The scoped PR workflow uses only a standard public-repository GitHub runner and
skips private repositories. It does not create caches or uploaded artifacts.
Two bounded synthetic PNG screenshots are retained in workflow logs between
`SYNTHETIC_PNG_BEGIN/END` markers; concatenate the `SYNTHETIC_PNG_DATA` payloads
and base64-decode to review them. Logs avoid unverified artifact-storage spending.
If this repository becomes private, verify billing safeguards before changing
that guard. Browser mocks prove TransportReceipt handling, not physical printing.
