# Changelog

All notable changes to this project will be documented in this file.

## [Unreleased]

### Changed

- Canvas-first web editor: the label sits in a ruled print zone (100 × 150 mm, 800 × 1200 dots, 203 dpi) with a safe-margin guide, a Thermal preview of the exact one-bit dots that print, Fit and 1:1 zoom, and a docked inspector on wide screens.
- The print-intent panel lists what will be sent, the readiness checks, the last `TransportReceipt`, and which session the editor and MCP each hold.
- A copied element can be pasted onto another PDF page. Arrow keys nudge the selection by one dot.
- The editor's state moved from one 721-line component into a tested store, single-purpose hooks and small components.

### Removed

- The legacy Konva editor components, reducer and template browser, the Express `apps/api` app, and the legacy template and layer helpers in `@tls/core`. `@tls/templates` is now data only.

## [0.1.0] - 2026-03-03

### Added

- React + Konva label editor with multi-layer canvas support (text, shape, image).
- Transform tooling (move/resize/rotate), snap guides, optional grid, z-order controls.
- Undo/redo and keyboard shortcut system.
- Template browser with starter packs and local save flow.
- Image upload pipeline with reusable local image library.
- Clipboard image paste support for fast composition.
- API endpoints for health, templates, render, and print-job orchestration.
- Shared core package with layer/template helpers and reducer tests.

### Improved

- Larger controls and stronger visual hierarchy for better usability.
- Mobile layout and desktop workflow parity.

### Notes

- Print pipeline is currently orchestration-first; real device execution hardening is next.

