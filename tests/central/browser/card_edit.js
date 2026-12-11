// Editing on the board card: set the priority from its chip (a toast offers Undo, which puts it back), rename the task
// with the pencil, and give it to the pool after the picker's confirm step.
// Usage: node card_edit.js <base url> <email> <password> <task number>
// Prints one JSON line: {"ok": true} or {"ok": false, "error": "..."}; exits 3 when Playwright or Chromium is missing.
let chromium;
try { ({ chromium } = require('playwright')); } catch (e) { console.log(JSON.stringify({ skip: 'no playwright' })); process.exit(3); }
const [base, email, password, number] = process.argv.slice(2);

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
    const card = `[data-task="${number}"]`;
    const attr = name => page.locator(card).getAttribute(name);
    await page.click(`${card} [data-tchip="priority"]`);
    await page.click('.tpicker >> text=P1');
    await page.waitForFunction(n => document.querySelector(`[data-task="${n}"]`).getAttribute('data-priority') === '1', number);
    await page.click('.toast-undo');
    await page.waitForFunction(n => document.querySelector(`[data-task="${n}"]`).getAttribute('data-priority') === '3', number);
    await page.locator(card).hover();
    await page.click(`${card} [data-tchip="title"]`);
    await page.fill(`${card} .tcard-rename`, 'Renamed on the card');
    await page.keyboard.press('Enter');
    await page.waitForFunction(n => document.querySelector(`[data-task="${n}"] .tcard-title`).textContent === 'Renamed on the card', number);
    await page.click(`${card} [data-tchip="assignee"]`);
    await page.click('.tpicker >> text=Pool');
    await page.waitForSelector('.tpicker-q');
    await page.click('.tpicker >> text=Put it in the pool');
    await page.waitForFunction(n => document.querySelector(`[data-task="${n}"]`).getAttribute('data-assignee') === '', number);
    if ((await attr('data-assignee')) !== '') throw new Error('the task did not go to the pool');
    if (errors.length) throw new Error('page errors: ' + errors.join('; '));
    console.log(JSON.stringify({ ok: true }));
  } catch (e) {
    console.log(JSON.stringify({ ok: false, error: String(e && e.message || e) }));
  } finally {
    await browser.close();
  }
})();
