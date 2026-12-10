// Drags to-do cards in Chromium (central task T-41, D3). Usage: node todo_drag.js <base url> <email> <password> <first> <second>
// Prints one JSON line: {"ok": true} or {"ok": false, "error": "..."}; exits 3 when Playwright or Chromium is missing.
let chromium;
try { ({ chromium } = require('playwright')); } catch (e) { console.log(JSON.stringify({ skip: 'no playwright' })); process.exit(3); }
const [base, email, password, first, second] = process.argv.slice(2);

(async () => {
  let browser;
  try { browser = await chromium.launch(); } catch (e) { console.log(JSON.stringify({ skip: 'no chromium' })); process.exit(3); }
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    await page.goto(base + '/signin');
    await page.fill('input[name=email]', email);
    await page.fill('input[name=password]', password);
    await Promise.all([page.waitForURL(base + '/now'), page.click('main form button[type=submit]')]);
    await page.goto(base + '/todos');
    const handle = await page.locator(`[data-todo="${first}"] [data-drag-handle]`).boundingBox();
    const target = await page.locator('[data-col="doing"] [data-drop]').boundingBox();
    await page.mouse.move(handle.x + 4, handle.y + 4);
    await page.mouse.down();
    await page.mouse.move(handle.x + 30, handle.y + 30, { steps: 5 });
    await page.mouse.move(target.x + target.width / 2, target.y + 10, { steps: 10 });
    await page.mouse.up();
    await page.waitForSelector(`[data-col="doing"] [data-todo="${first}"]`);
    await page.waitForResponse(r => r.url().endsWith(`/todos/${first}/move`)).catch(() => {});
    await page.waitForTimeout(300);
    await page.reload();
    if (await page.locator(`[data-col="doing"] [data-todo="${first}"]`).count() !== 1) throw new Error('the dragged card is not in In progress after a reload');
    if (await page.locator(`[data-col="todo"] [data-todo="${second}"]`).count() !== 1) throw new Error('the other card moved');
    await page.locator(`[data-todo="${second}"]`).focus();
    const saved = page.waitForResponse(r => r.url().endsWith(`/todos/${second}/move`));
    await page.keyboard.press('Alt+ArrowRight');
    await saved;
    console.log(JSON.stringify({ ok: true }));
  } catch (e) {
    console.log(JSON.stringify({ ok: false, error: String(e && e.message || e) }));
  } finally {
    await browser.close();
  }
})();
