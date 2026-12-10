// Drags down the Now page's day to pick a slot and adds it (decision record 0014). Usage:
// node now_drag.js <base url> <email> <password> <start minute> <end minute>
// Prints one JSON line: {"ok": true} or {"ok": false, "error": "..."}; exits 3 when Playwright or Chromium is missing.
let chromium;
try { ({ chromium } = require('playwright')); } catch (e) { console.log(JSON.stringify({ skip: 'no playwright' })); process.exit(3); }
const [base, email, password, from, to] = process.argv.slice(2);

(async () => {
  let browser;
  try { browser = await chromium.launch(); } catch (e) { console.log(JSON.stringify({ skip: 'no chromium' })); process.exit(3); }
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on('pageerror', e => errors.push(String(e)));
    await page.goto(base + '/signin');
    await page.fill('input[name=email]', email);
    await page.fill('input[name=password]', password);
    await Promise.all([page.waitForURL(base + '/now'), page.click('main form button[type=submit]')]);
    await page.waitForSelector('[data-now-grid].timeline');
    const grid = await page.evaluate(() => { const el = document.querySelector('[data-now-grid]'); return [+el.dataset.start, +el.dataset.end]; });
    const day = page.locator('.now-day');
    await day.evaluate((el, m) => { el.scrollTop = (m[0] - m[1]) / 60 * 56 - 40; }, [+from, grid[0]]);
    const box = await page.locator('.now-slots').boundingBox();
    const yAt = m => box.y + (m - grid[0]) / (grid[1] - grid[0]) * box.height;
    await page.mouse.move(box.x + box.width / 2, yAt(+from) + 3);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width / 2, yAt(+to) - 3, { steps: 6 });
    await page.mouse.up();
    await page.waitForSelector('dialog[open][data-now-pick]');
    await page.fill('dialog input[name=text]', 'Dragged slot');
    await Promise.all([page.waitForNavigation(), page.click('dialog button[type=submit]')]);
    if (await page.locator('.now-slot', { hasText: 'Dragged slot' }).count() !== 1) throw new Error('the dragged slot is not on the day');
    if (errors.length) throw new Error('page errors: ' + errors.join('; '));
    console.log(JSON.stringify({ ok: true }));
  } catch (e) {
    console.log(JSON.stringify({ ok: false, error: String(e && e.message || e) }));
  } finally {
    await browser.close();
  }
})();
