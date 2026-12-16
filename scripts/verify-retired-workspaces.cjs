// Isolated UI smoke test. Build frontend first. Optional runner/executable overrides match verify-record-detail.cjs.
const { chromium } = require(process.env.OPATEK_BROWSER_PACKAGE || 'playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const frontend = process.env.OPATEK_FRONTEND_ROOT || path.resolve(__dirname, '../frontend');
const dist = path.join(frontend, 'dist');
const strain = { id: 'strain', name: 'Blue Oyster', code: 'ST-001', has_picture: 0, revision: 1 };
const records = [];
const writes = [];
const inventoryRequests = [];
const errors = [];

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.OPATEK_BROWSER_EXECUTABLE || undefined, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1400, height: 900 } });
    page.on('pageerror', error => errors.push(error.message));
    await page.route('http://fixture.test/**', async route => {
      const { pathname } = new URL(route.request().url());
      if (!pathname.startsWith('/api/v1/')) {
        return route.fulfill({ path: path.join(dist, pathname === '/' ? 'index.html' : pathname) });
      }
      const endpoint = pathname.slice(8);
      let data = { items: [] };
      if (endpoint.startsWith('inventory')) inventoryRequests.push(endpoint);
      if (endpoint === 'session') data = { csrf_token: 'fixture' };
      if (endpoint === 'health') data = { status: 'ok', application: 'Opa TEK' };
      if (endpoint === 'storage') data = { status: 'ready', schema_revision: '1', record_count: records.length };
      if (endpoint === 'preferences/appearance') data = { sidebar_collapsed: false, revision: 1 };
      if (endpoint.startsWith('preferences/cultures/')) {
        data = { view: 'cards', sort: 'recent', archive: 'current', query: '', lifecycle: '', revision: 0 };
      }
      if (endpoint === 'dashboard') {
        data = {
          today: '2026-12-15', active: [], attention: [], ready_count: 0, culture_counts: { growing: {}, ready: {} },
          stage_alerts: [], open_containers: 0, container_stages: {},
          rooms: Object.fromEntries(['dark-box', 'boom-room', 'chill-box'].map(room => [room, { count: 0, temperature_f: null }])),
          // A legacy server response must not reintroduce inventory in the interface.
          inventory: { consumables: 1, empty: 0, equipment: 1, allocated: 0 },
          activity: [{ event_id: 'old', sequence: 1, occurred_at: '2026-12-14', kind: 'inventory', name: 'Legacy stock movement', action: 'adjustment', target_id: null }],
        };
      }
      if (endpoint === 'boom-room/current') data = { status: 'disconnected', last: null };
      if (endpoint === 'collection') data = { items: [strain] };
      if (endpoint === 'cultures') {
        if (route.request().method() === 'POST') {
          const payload = route.request().postDataJSON();
          writes.push(payload);
          const record = { ...payload, id: 'fixture-record', code: 'AG-0001', kind: 'culture', strain_name: strain.name,
            lifecycle: 'growing', revision: 1, archived_at: null, cover_id: null, last_observed_on: null,
            remaining_ml: null, capacity_ml: null, syringe_content: null };
          records.push(record);
          data = { items: [record] };
        } else data = { items: records };
      }
      return route.fulfill({ json: data });
    });

    await page.goto('http://fixture.test/#/command-center');
    const nav = page.getByRole('navigation', { name: 'Main navigation' });
    const names = await nav.locator('a').evaluateAll(links => links.map(link => link.getAttribute('aria-label')));
    assert.equal(names[names.indexOf('Chill Box') + 1], 'Grows');
    assert(!names.includes('Inventory') && !names.includes('Lab Workflows') && !names.includes('Grows & Harvests'));
    await page.getByText('No growing cultures.').waitFor();
    assert.equal(await page.getByRole('heading', { name: 'Inventory Summary' }).count(), 0);
    assert.equal(await page.getByText('Legacy stock movement').count(), 0);

    for (const retired of ['inventory?history=1', 'workflows']) {
      await page.goto('http://fixture.test/#/' + retired);
      await page.waitForURL('**/#/command-center');
      await page.getByText('No growing cultures.').waitFor();
    }

    await page.goto('http://fixture.test/#/agar?create=receive');
    const form = page.locator('section[aria-labelledby="register-cultures"]');
    await form.getByRole('heading', { name: 'Receive Material' }).waitFor();
    assert.equal(await form.getByText(/inventory/i).count(), 0);
    await form.getByLabel('Name', { exact: true }).fill('Fixture plate');
    await form.getByLabel('Strain', { exact: true }).selectOption('strain:strain');
    await form.getByLabel('Form', { exact: true }).fill('Plate');
    await form.getByLabel('Acquired on').fill('2026-12-15');
    await form.getByLabel('Origin', { exact: true }).fill('Fixture supplier');
    await form.getByRole('button', { name: 'Save received material' }).click();
    await page.getByRole('heading', { name: 'Registration complete' }).waitFor();
    assert.equal(writes.length, 1);
    assert(!Object.hasOwn(writes[0], 'inventory'));
    assert.equal(writes[0].name, 'Fixture plate');
    assert.equal(writes[0].strain_id, 'strain');

    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByRole('navigation', { name: 'Phone navigation' }).getByRole('button', { name: 'More' }).click();
    const mobile = await page.locator('.phone-menu-links a').allTextContents();
    assert.equal(mobile[mobile.indexOf('Chill Box') + 1], 'Grows');
    assert(!mobile.includes('Inventory') && !mobile.includes('Lab Workflows'));
    assert.deepEqual(inventoryRequests, []);
    assert.deepEqual(errors, []);
    console.log('UI smoke passed: desktop/mobile navigation, retired bookmarks, legacy dashboard activity hidden, registration without inventory, zero inventory API requests.');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });

