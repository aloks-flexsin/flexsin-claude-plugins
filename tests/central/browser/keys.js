// Board keyboard and in-place reload: j focuses the first card, Enter opens it in the side panel, Esc closes it, / goes
// to search, and a Group by change reloads the board in place (lanes appear, the address changes, no full page load).
// Usage: node keys.js <base url> <email> <password>
// Prints one JSON line: {"ok": true} or {"ok": false, "error": "..."}; exits 3 when Playwright or Chromium is missing.
let chromium;
try { ({ chromium } = require('playwright')); } catch (e) { console.log(JSON.stringify({ skip: 'no playwright' })); process.exit(3); }
const [base, email, password] = process.argv.slice(2);

(async () => {
  let browser;
  try { browser = await chromium.launch(); } catch (e) { console.log(JSON.stringify({ skip: 'no chromium' })); process.exit(3); }
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
    const errors = [];
    page.on('pageerror', e => errors.push(String(e)));
    await page.goto(base + '/signin');
    await page.fill('input[name=email]', email);
    await page.fill('input[name=password]', password);
    await Promise.all([page.waitForURL(u => !String(u).includes('/signin')), page.click('main form button[type=submit]')]);
    await page.goto(base + '/projects/alpha/tasks?view=board&group=none');
    await page.evaluate(() => { window.__same = true; });
    await page.locator('body').click({ position: { x: 5, y: 500 } });
    await page.keyboard.press('j');
    const focused = await page.evaluate(() => document.activeElement.hasAttribute('data-task'));
    if (!focused) throw new Error('j did not focus a card');
    await page.keyboard.press('Enter');
    await page.waitForSelector('[data-task-panel]:not([hidden])');
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-task-panel][hidden]', { state: 'attached' });
    await page.keyboard.press('/');
    if (!(await page.evaluate(() => document.activeElement.id === 'task-q'))) throw new Error('/ did not focus search');
    await page.selectOption('#task-group', 'priority');
    await page.waitForSelector('.lanes[data-lanes="priority"]');
    if (!(await page.evaluate(() => window.__same))) throw new Error('Group by reloaded the whole page');
    if (!page.url().includes('group=priority')) throw new Error('the address did not change');
    if (errors.length) throw new Error('page errors: ' + errors.join('; '));
    console.log(JSON.stringify({ ok: true }));
  } catch (e) {
    console.log(JSON.stringify({ ok: false, error: String(e && e.message || e) }));
  } finally {
    await browser.close();
  }
})();
