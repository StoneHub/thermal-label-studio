# Pi label service

This service keeps the Pi Zero W small. It serves Thermal Label Studio's static web build and accepts bounded Phomemo PM-241-BT label intents and approved existing Geeetech M1 jobs on `127.0.0.1:8142`.

The browser does the expensive work. It imports images or PDFs, applies the selected centered crop and quarter-turn orientation, rasterizes the exact preview, converts it to a one-bit `800 x 1200` PBM, and records the SHA-256 and black-pixel count. The Pi validates those fields and creates the raw TSPL itself.

The label operation is `POST /api/print-label-image`. It requires the `phomemo-pm241bt-4x6` profile and `maxAttempts: 1`. It stores consumed task IDs in `/var/lib/fleet-print-node/receipts` and never resubmits one. Those safety receipts are not user-visible print history.

The editor's Recent uploads carousel uses `GET /api/artwork`, `POST /api/artwork`, and `GET /api/artwork/<sha256>`. It stores only the original uploaded image or PDF plus compact metadata. Equal source bytes deduplicate to one content-hash record; editing and printing do not add records. There is no delete endpoint. The service binds to localhost so a verified Tailscale Serve configuration can expose it to the primary tailnet without opening a LAN listener. The CUPS queue still uses the historical name `OFFNOVA_N-6140`; treat that as an implementation detail, not the printer identity.

## Agent tools (MCP)

The receiver also serves an MCP endpoint at `POST /mcp` (Streamable HTTP, stateless JSON responses; `GET /mcp` returns 405). Through Tailscale Serve (or another HTTPS proxy), any tailnet agent can add it:

```bash
claude mcp add --transport http thermal-label https://<pi-host>/mcp
```

For Codex, add `[mcp_servers.thermal_label]` with `url = "https://<pi-host>/mcp"`.

Tools (`label_mcp.py`):

- `printer_status`: the same label readiness as `/api/status`.
- `artwork_list`, `artwork_upload`: the Recent uploads store (images and PDFs). Agents with a shell should upload with `curl --data-binary @file -H 'content-type: application/pdf' -H 'x-artwork-name: return.pdf' https://<pi-host>/api/artwork` instead of sending base64 through the conversation.
- `artwork_find_label`: the shipping label on an image or PDF page: its pixel crop, the clockwise rotation that stands it upright (read from the bar codes' direction), and the bar codes it holds. Dashed cut lines split the page and the label is the region with the most bar code area; inside it the crop is the block of ink around the bar codes. The web editor's Find label or QR uses the same method.
- `artwork_find_qr`: decoded text, pixel box and quiet-zone crop of each QR code (zbar).
- `label_prepare`: crop (`"label"`, `"qr"`, `"full"` or a pixel rectangle), PDF `page`, clockwise rotation (`auto` uses the label's own turn for `"label"`, otherwise turns wide crops sideways), `scalePercent` (100 is the largest size that fits) and threshold (128 for label and QR crops, else 168). It returns the exact one-bit 800 x 1200 label as a PNG plus a `preparedId` (the PBM's SHA-256). For label and QR crops it re-scans the finished label and reports `codeCheck` (`readable` when every code still reads, `upright` when they read the right way up). Nothing prints.
- PDFs: pages render at 216 dpi with `pdftoppm`. Without `page`, label and QR searches check the first 6 pages and report the page they used.
- `label_print`: prints one `preparedId` through the same `submit_once` path as `/api/print-label-image`, with a caller task ID, `maxAttempts: 1` and the same consumed-ID receipts. It refuses when the printer is not ready.

Image work runs on the Pi with Debian's `python3-pil`, `python3-pyzbar` and `poppler-utils` (the deploy script installs them). One image is processed at a time, sources are capped at 16 megapixels, and MCP requests at 12 MB. Prepared labels live in `/var/lib/fleet-print-node/prepared`, newest 40 kept. Requests carrying a foreign `Origin` header are refused. The endpoint adds no new listener, shell, path or URL input: it reads only content-hash artwork records and writes only prepared previews and the existing label receipts. PDF pages are rendered by running `pdfinfo` and `pdftoppm` directly (no shell) on the stored file, into a temporary directory. `pdfinfo` reads the page's size first, so a page over 16 megapixels at 216 dpi is refused before it is drawn, and `pdftoppm` is held to that checked size. One page gets at most 60 s, and a search across pages at most 90 s in all.

The deploy also writes `/opt/fleet-print-node/DEPLOYED.json` with the repository, commit, dirty flag and deploy time.

The deployment layout is:

```text
/opt/fleet-print-node/{label_studio_server.py,geeetech_adapter.py,label_mcp.py,DEPLOYED.json}
/etc/fleet-print-node/approved-3d-files.json
/opt/fleet-print-node/studio/index.html
/etc/systemd/system/fleet-label-studio.service
/var/lib/fleet-print-node/{artwork,prepared,receipts,spool}
```

Build the static editor on a development machine with `pnpm --filter @tls/web build`, then deploy the build and service through SSH:

```bash
scripts/deploy-pi-label-studio.sh user@pi-host
# or with an explicit static build directory:
scripts/deploy-pi-label-studio.sh /absolute/path/to/apps/web/dist user@pi-host
```

The script copies the static build, Python receiver and adapter, and systemd unit (substituting `User=`/`Group=` from `SERVICE_USER` or the SSH target user); it seeds a disabled 3D allowlist only if no existing allowlist is present. It never provisions credentials, installs the credential drop-in, or enables 3D. Do not install the Node.js workspace or PDF tooling on the Pi.

Before enabling the service, verify the live CUPS queue and USB URI. Before exposing it, inspect the Pi's installed `tailscale serve --help` and use the syntax supported by that exact version. The service is not physically accepted until the printer is attached and one watched label prints once.


## Bounded 3D start

`GET /api/status` preserves the existing label fields and adds `threeD` with fixed readiness evidence. `POST /api/start-3d-existing` accepts this cold-start request:

```json
{
  "taskId": "caller-unique-task-0001",
  "maxAttempts": 1,
  "printer": "geeetech-m1",
  "fileId": "foot-canary-v1",
  "sha256": "cc3afd0bb0496af8ad5912792a85e4595263c0fdce6359f7194ac5580145b655"
}
```

The repository allowlist ships disabled. The approved 2026-11-03 deployment enabled its single reviewed canary entry on the Pi; the dated observation records the sample start and outcome. The only reviewed entry names the existing, previously successful `GM1_tmpmncwvukhstandalone_foot.stl.gcode`; no G-code is embedded, generated, uploaded, sliced or modified. Its 701522-byte SHA-256 and OctoPrint SHA-1 are pinned. An alias and matching SHA-256 bind each request to that reviewed artifact; extra fields, raw paths and URLs are rejected.

The adapter uses authenticated `http://127.0.0.1:5000` only, with proxies and redirects disabled. It checks the connected CH340 device against the stable serial symlink and USB identity, 250000 baud, the paired `_default` M1 profile/model, its rectangular 100 x 110 x 100 mm volume with a lower-left origin and no custom box, one 0.4 mm extruder, idle/ready flags, and zero temperature offsets. Cold starts require heater targets off and readings at or below 50 C. The pairing is USB/profile evidence, not a fresh firmware challenge. The prior live firmware identity remains in the dated observation. The approved file digest is the review boundary for its G-code, settings and dimensions; adding another file requires a separate review and allowlist change.

For an operator-preheated PLA start, the root-owned file entry must also pin `"preheatTargets": {"bed": 50, "tool0": 190}` (example in °C). Use only reviewed targets compatible with that file: integer bed 1–50 and nozzle 170–215. Status lists only matching files when warm. When `evidence.requiresPreheatedIntent` is true, include `"preheated": true` in the approved single start. Both targets must match exactly and readings must be within 5 °C on both checks. This option never sets a temperature or changes firmware protections.

Before the sole mutating request, it verifies file metadata, downloads and hashes the actual existing bytes, then rechecks metadata and current readiness. A process-shared file lock excludes concurrent starts. An exclusive task receipt is fsynced, along with its directory, before the side effect. The one backend mutation is OctoPrint's documented file selection with `print: true`; there are no upload, slice, arbitrary G-code, heat/motion or cancel endpoints. Three bounded readback polls may establish `Printing` for the exact file. Only that observation returns `status: started`, `attempts: 1`; physical completion remains unknown. A 204 response alone never proves Printing.

A timeout, lost response, wrong-file readback, incomplete state or failed post-start receipt update leaves a durable `submitting`/`unknown` interlock. This blocks every later 3D request, including different task IDs. Never retry, clear the receipt, or use a new ID to work around an uncertain outcome. An operator must resolve the actual OctoPrint/physical state before a separately authorized administrative reconciliation; no reset/cancel/retry route is exposed. Duplicate tasks remain rejected across service restarts. Receipts are under `/var/lib/fleet-print-node/3d-receipts`, separate from label receipts.

OctoPrint has no hash-conditioned atomic start. Its authenticated administrators and uploaders remain trusted: nobody may replace the approved file during validation/start. The adapter serializes its own callers; it cannot lock out an independent OctoPrint UI or administrator. It checks twice and relies on OctoPrint to reject a start while busy. This limit must be accepted before deployment, or a stronger OctoPrint-side transaction must be implemented first.

## Deployment and credential handling

The base unit enforces `ProtectHome`, `ProtectSystem`, `NoNewPrivileges`, and a loopback listener (`127.0.0.1:8142`), with no new LAN/Tailscale listener or general execution tool.

The example `3d-credentials.conf.example` uses systemd `LoadCredential=octoprint-api-key:/etc/fleet-print-node/octoprint-api-key`. It is documentation, not installed automatically. The source key file must be root-owned mode 0600 and never enter Git or logs. A non-secret `SetCredential=octoprint-api-key:disabled` fallback keeps the unit running when the source file is absent; the adapter rejects this marker. The runtime reads only `$CREDENTIALS_DIRECTORY/octoprint-api-key` (private regular file); it does not read the protected OctoPrint home or accept credentials from requests. Missing credentials or a disabled/untrusted allowlist block 3D while labels continue to work. Systemd 252+ credential support is required; recheck support on any target before installation.

OctoPrint 1.11.6 requires `CONNECTION` for profile reads, alongside status/file-download/file-select/print permissions. Do not grant arbitrary administration permissions merely to satisfy this adapter.

After deployment, recheck module/source equality, systemd credential and hardening state, disabled/missing credential behavior, and both `/api/status` fields. Verify restart/boot behavior before claiming persistence. Do not run the sample JSON as part of deployment verification.

## Offline validation

```sh
python3 -m unittest discover -s services/pi-print-node -v
bash -n scripts/deploy-pi-label-studio.sh
```

The MCP image tests need Pillow, pyzbar (with libzbar) and the `qrcode` package to draw a synthetic screenshot; they skip without them. The PDF tests also need `pdftoppm` and `pdfinfo`. `fixtures/synthetic-return-page.png` is a made-up return page from thermal-label-studio's `e2e/fixtures/make_return_page.py`.

Tests use synthetic OctoPrint responses and temporary private state, never the live printer. They cover file/hash mutation, busy/mismatched machine state, strict inputs, missing credentials, duplicate/concurrent tasks, durable reservations, interrupted receipt writes, uncertain starts and exact-file Printing readback, plus existing label/artwork behavior.

API references: [OctoPrint file operations](https://docs.octoprint.org/en/main/api/files.html), [printer state](https://docs.octoprint.org/en/main/api/printer.html), [installed-version printer profile API source](https://github.com/OctoPrint/OctoPrint/blob/1.11.6/src/octoprint/server/api/printer_profiles.py), and [systemd credential semantics](https://github.com/systemd/systemd/blob/v252/man/systemd.exec.xml).
