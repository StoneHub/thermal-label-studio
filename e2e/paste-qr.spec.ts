import { test, expect, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
// The web app owns the decoder dependency; reuse it to prove the pasted label scans cleanly.
import jsQR from '../apps/web/node_modules/jsqr';

const QR_TEXT = 'https://example.com/return/TLS-E2E-0001';

async function setup(page: Page) {
  const submissions: any[] = [];
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin !== 'http://127.0.0.1:5173') return route.abort();
    if (url.pathname === '/api/status') return route.fulfill({ json: { service: 'fleet-print-node', printerProfileId: 'phomemo-pm241bt-4x6', label: { ready: true, configured: true, usbPresent: true, detail: 'Mock printer' } } });
    if (url.pathname === '/api/artwork') return route.fulfill({ status: route.request().method() === 'POST' ? 503 : 200, json: { items: [] } });
    if (url.pathname === '/api/print-label-image') {
      const intent = route.request().postDataJSON(); submissions.push(intent);
      return route.fulfill({ json: { taskId: intent.taskId, accepted: true, state: 'accepted', detail: 'Mock only' } });
    }
    return route.continue();
  });
  await page.goto('/');
  return { submissions, errors };
}

/** Decode the submitted 800 x 1200 PBM (set bit = black) and report horizontal ink bounds. */
function decodeLabel(intent: any) {
  const pbm = Buffer.from(intent.artifact.dataBase64, 'base64');
  const header = Buffer.from('P4\n800 1200\n');
  const raster = pbm.subarray(header.length);
  const rgba = new Uint8ClampedArray(800 * 1200 * 4);
  let left = 800, right = -1;
  for (let y = 0; y < 1200; y += 1) for (let x = 0; x < 800; x += 1) {
    const black = (raster[y * 100 + (x >> 3)] >> (7 - (x & 7))) & 1;
    const value = black ? 0 : 255;
    rgba.set([value, value, value, 255], (y * 800 + x) * 4);
    if (black) { left = Math.min(left, x); right = Math.max(right, x); }
  }
  return { code: jsQR(rgba, 800, 1200), left, right };
}

test('pasting a square return QR preserves the full code and margins without manual reframing, while keeping Fill label and Crop available', async ({ page }) => {
  const mock = await setup(page);
  const fixtureBase64 = fs.readFileSync(path.join(__dirname, 'fixtures', 'synthetic-return-qr.png')).toString('base64');

  // Slice the tight square QR (116 px symbol + 16 px quiet zone = 148 x 148) and paste it like Safari Copy Image.
  await page.evaluate(async (base64) => {
    const image = new Image();
    image.src = `data:image/png;base64,${base64}`;
    await image.decode();
    const canvas = document.createElement('canvas');
    canvas.width = 148;
    canvas.height = 148;
    const ctx = canvas.getContext('2d')!;
    ctx.drawImage(image, 284, 584, 148, 148, 0, 0, 148, 148);
    const blob = await new Promise<Blob>((resolve, reject) => canvas.toBlob(b => b ? resolve(b) : reject(new Error('blob failed')), 'image/png'));
    const dataTransfer = new DataTransfer();
    dataTransfer.items.add(new File([blob], 'image.png', { type: 'image/png' }));
    const event = new Event('paste', { bubbles: true, cancelable: true });
    Object.defineProperty(event, 'clipboardData', { value: dataTransfer });
    window.dispatchEvent(event);
  }, fixtureBase64);

  const labelImage = page.locator('.paper-svg image');
  await expect(labelImage).toBeVisible();
  await expect(labelImage).toHaveAttribute('preserveAspectRatio', 'xMidYMid meet');
  await expect(labelImage).toHaveAttribute('x', '40');
  await expect(labelImage).toHaveAttribute('y', '240');
  await expect(labelImage).toHaveAttribute('width', '720');
  await expect(labelImage).toHaveAttribute('height', '720');

  // Printing immediately (no manual Fit whole / Smaller workaround) produces a scannable QR with side margins.
  await page.getByRole('button', { name: 'Print', exact: true }).click();
  await expect.poll(() => mock.submissions.length).toBe(1);
  const printed = decodeLabel(mock.submissions[0]);
  expect(printed.code?.data).toBe(QR_TEXT);
  expect(printed.left).toBeGreaterThanOrEqual(40);
  expect(printed.right).toBeLessThanOrEqual(760);

  // Intentional Fill label and Fit whole controls remain available.
  await labelImage.click();
  await page.getByRole('button', { name: 'Controls', exact: true }).click();
  await expect(page.getByLabel('Size', { exact: true })).toHaveValue('90');
  await page.getByRole('button', { name: 'Fill label', exact: true }).click();
  await expect(labelImage).toHaveAttribute('preserveAspectRatio', 'xMidYMid slice');
  await expect(labelImage).toHaveAttribute('width', '800');
  await expect(labelImage).toHaveAttribute('height', '1200');
  await page.getByRole('button', { name: 'Fit whole', exact: true }).click();
  await expect(labelImage).toHaveAttribute('preserveAspectRatio', 'xMidYMid meet');
  await page.getByRole('button', { name: 'Close panel' }).click();

  // Intentional Crop remains available.
  await page.getByRole('button', { name: 'Crop', exact: true }).click();
  await expect(page.getByRole('toolbar', { name: 'Crop tools' })).toBeVisible();
  await page.getByRole('button', { name: 'Cancel', exact: true }).click();
  expect(mock.errors).toEqual([]);
});
