import { test, expect, type Page } from '@playwright/test';

// The studio shell: print-zone canvas, thermal preview, element copy/paste,
// and the wide-screen layout. Everything is synthetic and mocked.

function labelsPdf(pages: number): Buffer {
  const kids = Array.from({ length: pages }, (_, index) => `${3 + index * 2} 0 R`).join(' ');
  const font = 3 + pages * 2;
  const objects = ['<< /Type /Catalog /Pages 2 0 R >>', `<< /Type /Pages /Kids [${kids}] /Count ${pages} >>`];
  for (let index = 0; index < pages; index++) {
    objects.push(`<< /Type /Page /Parent 2 0 R /MediaBox [0 0 288 432] /Resources << /Font << /F1 ${font} 0 R >> >> /Contents ${4 + index * 2} 0 R >>`);
    const content = `BT /F1 26 Tf 24 350 Td (SYNTHETIC ${index + 1}) Tj ET\n24 100 ${40 + index * 30} 100 re f\n`;
    objects.push(`<< /Length ${Buffer.byteLength(content)} >>\nstream\n${content}endstream`);
  }
  objects.push('<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>');
  let source = '%PDF-1.4\n';
  const offsets: number[] = [];
  for (const [index, object] of objects.entries()) {
    offsets.push(Buffer.byteLength(source));
    source += `${index + 1} 0 obj\n${object}\nendobj\n`;
  }
  const xref = Buffer.byteLength(source);
  source += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  source += offsets.map(offset => `${String(offset).padStart(10, '0')} 00000 n \n`).join('');
  source += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(source);
}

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

/** A square with a left-to-right grey ramp and a black block: thresholding decides where ink stops. */
async function importRamp(page: Page) {
  const data = await page.evaluate(() => {
    const canvas = document.createElement('canvas'); canvas.width = 400; canvas.height = 400;
    const ctx = canvas.getContext('2d')!;
    const ramp = ctx.createLinearGradient(0, 0, 400, 0);
    ramp.addColorStop(0, 'black'); ramp.addColorStop(1, 'white');
    ctx.fillStyle = ramp; ctx.fillRect(0, 0, 400, 400);
    ctx.fillStyle = 'black'; ctx.fillRect(300, 300, 60, 60);
    return canvas.toDataURL().split(',')[1];
  });
  await page.getByLabel('Import artwork file').setInputFiles({ name: 'synthetic-ramp.png', mimeType: 'image/png', buffer: Buffer.from(data, 'base64') });
  await expect(page.locator('.paper-svg image')).toBeVisible();
}

/** The thermal preview canvas packed the way a PBM P4 bitmap is: one bit per dot, set = black. */
async function previewBits(page: Page) {
  await expect(page.locator('.paper-dots')).toBeVisible();
  return page.locator('.paper-dots').evaluate((canvas: HTMLCanvasElement) => {
    const { width, height } = canvas;
    const pixels = canvas.getContext('2d')!.getImageData(0, 0, width, height).data;
    const rowBytes = Math.ceil(width / 8);
    const bits = new Uint8Array(rowBytes * height);
    let black = 0;
    for (let y = 0; y < height; y += 1) for (let x = 0; x < width; x += 1) {
      if (pixels[(y * width + x) * 4] !== 0) continue;
      black += 1;
      bits[y * rowBytes + (x >> 3)] |= 0x80 >> (x & 7);
    }
    let binary = '';
    for (const byte of bits) binary += String.fromCharCode(byte);
    return { width, height, black, base64: btoa(binary) };
  });
}

test('Thermal preview shows exactly the dots the PrintIntent carries', async ({ page }) => {
  const mock = await setup(page);
  await importRamp(page);
  const preview = await previewBits(page);
  expect([preview.width, preview.height]).toEqual([800, 1200]);
  // A grey ramp is neither all ink nor no ink once thresholded.
  expect(preview.black).toBeGreaterThan(50_000);
  expect(preview.black).toBeLessThan(400_000);

  await page.getByRole('button', { name: 'Print', exact: true }).click();
  await expect.poll(() => mock.submissions.length).toBe(1);
  const intent = mock.submissions[0];
  expect(intent.maxAttempts).toBe(1);
  expect(intent.artifact.blackPixelCount).toBe(preview.black);
  const header = Buffer.from('P4\n800 1200\n');
  const sent = Buffer.from(intent.artifact.dataBase64, 'base64').subarray(header.length);
  expect(sent.equals(Buffer.from(preview.base64, 'base64'))).toBe(true);

  // Design shows the artwork instead; Thermal brings the dots back unchanged.
  await page.getByRole('group', { name: 'Preview' }).getByRole('button', { name: 'Design' }).click();
  await expect(page.locator('.paper-dots')).toBeHidden();
  await page.getByRole('group', { name: 'Preview' }).getByRole('button', { name: 'Thermal' }).click();
  expect((await previewBits(page)).base64).toBe(preview.base64);
  expect(mock.errors).toEqual([]);
});

test('a copied element pastes onto another PDF page as one undoable edit', async ({ page }) => {
  const mock = await setup(page);
  await page.getByLabel('Import artwork file').setInputFiles({ name: 'synthetic-labels.pdf', mimeType: 'application/pdf', buffer: labelsPdf(2) });
  await expect(page.getByText('Page 1 of 2', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Text', exact: true }).click();
  await page.getByLabel('Label text').fill('FRAGILE');
  await page.getByRole('button', { name: 'Done', exact: true }).click();
  await page.locator('.paper-svg text').click();
  await page.getByRole('button', { name: 'Controls', exact: true }).click();
  await page.getByRole('button', { name: 'Copy', exact: true }).click();
  await page.getByRole('button', { name: 'Close panel' }).click();

  await page.getByRole('button', { name: 'Next', exact: true }).click();
  await expect(page.getByText('Page 2 of 2', { exact: true })).toBeVisible();
  await expect(page.locator('.paper-svg text')).toHaveCount(0);
  await page.getByRole('button', { name: 'Controls', exact: true }).click();
  await page.getByRole('button', { name: 'Paste', exact: true }).click();
  await page.getByRole('button', { name: 'Close panel' }).click();
  await expect(page.locator('.paper-svg text')).toContainText('FRAGILE');
  // The pasted copy is selected and sits where the original did.
  await expect(page.getByLabel('Selected text frame')).toBeVisible();

  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  await expect(page.locator('.paper-svg text')).toHaveCount(0);
  await page.getByRole('button', { name: 'Previous', exact: true }).click();
  await expect(page.locator('.paper-svg text')).toContainText('FRAGILE');
  expect(mock.submissions).toHaveLength(0);
  expect(mock.errors).toEqual([]);
});

test('the phone keeps the tools in reach and names the session it edits', async ({ page }) => {
  const mock = await setup(page);
  await expect(page.getByRole('toolbar', { name: 'Label tools' })).toBeVisible();
  await expect(page.getByLabel('Print zone')).toContainText('100 × 150 mm');
  await expect(page.getByText('Drop, paste or import')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Print', exact: true })).toBeDisabled();
  await page.getByRole('button', { name: 'Open printer details' }).click();
  const panel = page.getByRole('dialog', { name: 'Print intent panel' });
  await expect(panel).toContainText('phomemo-pm241bt-4x6');
  await expect(panel).toContainText('1 · no retry');
  await expect(panel).toContainText('This browser · memory only');
  await expect(panel).toContainText('Separate session · not synced');
  await expect(panel.getByRole('list', { name: 'Print readiness' }).getByText('Blocked')).toHaveCount(1);
  await page.keyboard.press('Escape');
  await expect(panel).toBeHidden();
  expect(mock.errors).toEqual([]);
});

test.describe('wide screen', () => {
  test.use({ viewport: { width: 1280, height: 800 }, isMobile: false, hasTouch: false, deviceScaleFactor: 1 });

  test('the inspector is docked beside a ruled print zone', async ({ page }) => {
    const mock = await setup(page);
    await importRamp(page);
    const inspector = page.getByRole('complementary', { name: 'Inspector' });
    for (const heading of ['Selection', 'Layers', 'Uploads', 'Print intent']) {
      await expect(inspector.getByRole('heading', { name: heading })).toBeVisible();
    }
    await expect(page.getByRole('button', { name: 'Controls', exact: true })).toBeHidden();
    await expect(page.getByLabel('Print zone')).toHaveText(/100 × 150 mm.*3\.94 × 5\.91 in.*800 × 1200 dots.*203 dpi/);
    await expect(inspector).toContainText('Separate session · not synced');
    await expect(inspector).toContainText('1 · no retry');
    await expect(page.locator('.safe-zone')).toBeVisible();
    await expect(page.locator('.ruler-top .tick-inch')).toHaveCount(4);

    // The label is the largest thing on screen and stays whole.
    const paper = (await page.locator('.paper-frame').boundingBox())!;
    expect(paper.width / paper.height).toBeCloseTo(800 / 1200, 2);
    expect(paper.y + paper.height).toBeLessThanOrEqual(800);

    // 1:1 draws the 100 mm label at 100 CSS millimetres.
    await page.getByRole('group', { name: 'Zoom' }).getByRole('button', { name: '1:1' }).click();
    await expect.poll(async () => (await page.locator('.paper-frame').boundingBox())!.width).toBeCloseTo(100 * 96 / 25.4, 0);
    await expect(page.getByLabel('Zoom level')).toHaveText('100%');
    await page.getByRole('button', { name: 'Guides' }).click();
    await expect(page.locator('.safe-zone')).toHaveCount(0);
    expect(mock.errors).toEqual([]);
  });

  test('drag, arrow keys and the turn handle edit the selected image directly', async ({ page }) => {
    const mock = await setup(page);
    await importRamp(page);
    const image = page.locator('.paper-svg image');
    await expect(image).toHaveAttribute('x', '40');
    await expect(image).toHaveAttribute('y', '240');
    await image.click();
    await expect(page.getByLabel('Selected image frame')).toBeVisible();

    await page.keyboard.press('ArrowRight');
    await expect(image).toHaveAttribute('x', '41');
    await page.keyboard.press('Shift+ArrowDown');
    await expect(image).toHaveAttribute('y', '250');
    await page.keyboard.press('Control+z');
    await expect(image).toHaveAttribute('y', '240');
    await page.keyboard.press('Control+z');
    await expect(image).toHaveAttribute('x', '40');

    // Drag down by a quarter of the label height.
    const paper = (await page.locator('.paper-frame').boundingBox())!;
    await page.mouse.move(paper.x + paper.width / 2, paper.y + paper.height / 2);
    await page.mouse.down();
    await page.mouse.move(paper.x + paper.width / 2, paper.y + paper.height / 2 + paper.height / 8, { steps: 6 });
    await page.mouse.up();
    await expect.poll(async () => Number(await image.getAttribute('y'))).toBeGreaterThan(380);
    await expect(image).toHaveAttribute('x', '40');

    await page.getByRole('button', { name: 'Turn a quarter turn' }).click();
    await expect(page.getByRole('complementary', { name: 'Inspector' })).toContainText('90°');
    expect(await page.locator('.paper-svg').innerHTML()).toContain('rotate(90');

    // Copy and paste with the keyboard, then delete the copy.
    await page.keyboard.press('Control+c');
    await page.evaluate(() => window.dispatchEvent(new Event('paste', { bubbles: true, cancelable: true })));
    await expect(image).toHaveCount(2);
    await page.keyboard.press('Delete');
    await expect(image).toHaveCount(1);
    expect(mock.submissions).toHaveLength(0);
    expect(mock.errors).toEqual([]);
  });
});
