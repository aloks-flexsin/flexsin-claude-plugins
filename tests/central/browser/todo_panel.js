// Edits to-dos on the board in Chromium (central task T-44). Usage: node todo_panel.js <base url> <email> <password> <n>
// Prints one JSON line: {"ok": true} or {"ok": false, "error": "..."}; exits 3 when Playwright or Chromium is missing.
let chromium;
try { ({ chromium } = require('playwright')); } catch (e) { console.log(JSON.stringify({ skip: 'no playwright' })); process.exit(3); }
const [base, email, password, n] = process.argv.slice(2);
const card = `[data-todo="${n}"]`;

(async () => {
  let browser;
  try { browser = await chromium.launch(); } catch (e) { console.log(JSON.stringify({ skip: 'no chromium' })); process.exit(3); }
  try {
    const page = await browser.newPage({ viewport: { width: 1400, height: 900 } });
    const saved = (path) => page.waitForResponse(r => r.url().endsWith(path) && r.request().method() === 'POST');
    await page.goto(base + '/signin');
    await page.fill('input[name=email]', email);
    await page.fill('input[name=password]', password);
    await Promise.all([page.waitForURL(base + '/now'), page.click('main form button[type=submit]')]);
    await page.goto(base + '/todos');

    // Open the panel from the card's title; the address says so.
    await page.click(`${card} [data-todo-open]`);
    await page.waitForSelector('[data-todo-panel]:not([hidden]) [data-todo-edit]');
    if (!page.url().includes('open=' + n)) throw new Error('the address does not name the open to-do');

    // An estimate saved as you leave the field shows on the card.
    await page.fill('[data-todo-panel] input[name=est]', '3');
    let s = saved(`/todos/${n}`);
    await page.press('[data-todo-panel] input[name=est]', 'Tab');
    await s;
    await page.waitForSelector(`${card} .todo-est:has-text("3 h")`);

    // A checklist step added in the panel stays in the panel.
    await page.fill('[data-todo-panel] input[name=text]', 'Write the agenda');
    s = saved(`/todos/${n}/checks`);
    await page.press('[data-todo-panel] input[name=text]', 'Enter');
    await s;
    await page.waitForSelector('[data-todo-panel] .todo-checks li:has-text("Write the agenda")');

    // Esc closes; ?open= opens again on load.
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-todo-panel]', { state: 'hidden' });
    await page.goto(base + '/todos?open=' + n);
    await page.waitForSelector('[data-todo-panel]:not([hidden])');
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-todo-panel]', { state: 'hidden' });

    // Rename by double-click.
    await page.dblclick(`${card} [data-todo-open]`);
    await page.keyboard.type('Renamed on the board');
    s = saved(`/todos/${n}`);
    await page.keyboard.press('Enter');
    await s;
    await page.waitForSelector(`${card} [data-todo-open]:has-text("Renamed on the board")`);
    if (await page.locator('[data-todo-panel]:not([hidden])').count()) throw new Error('a double click opened the panel');

    // Priority from the chip.
    await page.hover(card);
    await page.click(`${card} [data-chip="priority"]`);
    s = saved(`/todos/${n}`);
    await page.click('.todo-picker .todo-pick.p1');
    await s;
    await page.waitForSelector(`${card}.p1`);

    // Done from the card.
    await page.hover(card);
    s = saved(`/todos/${n}/done`);
    await page.click(`${card} .todo-done-btn`);
    await s;
    await page.waitForSelector(`[data-col="done"] ${card}`);
    console.log(JSON.stringify({ ok: true }));
  } catch (e) {
    console.log(JSON.stringify({ ok: false, error: String(e && e.message || e) }));
  } finally {
    await browser.close();
  }
})();
