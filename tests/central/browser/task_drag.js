// The board grouped by priority: dragging a card to the P1 lane in its own column saves priority 1 (it stays after a
// reload), and a drop on another column is refused (the card goes back, nothing is saved).
// Usage: node task_drag.js <base url> <email> <password> <task number>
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
    const board = base + '/projects/alpha/tasks?view=board&group=priority';
    await page.goto(board);
    const card = `.lanes [data-task="${number}"]`;
    const laneOf = () => page.locator(card).evaluate(el => el.parentElement.getAttribute('data-lane'));
    if ((await laneOf()) !== '3') throw new Error('the card should start in the P3 lane');
    const drag = async (target) => {
      const from = await page.locator(card).boundingBox(), to = await page.locator(target).boundingBox();
      await page.mouse.move(from.x + 20, from.y + 10);
      await page.mouse.down();
      await page.mouse.move(from.x + 30, from.y + 30, { steps: 4 });
      await page.mouse.move(to.x + to.width / 2, to.y + to.height / 2, { steps: 12 });
      await page.mouse.up();
    };
    await drag('.lane-cell[data-lane="1"][data-col="planning"]');      // another column: refused
    if ((await laneOf()) !== '3') throw new Error('a drop on another column moved the card');
    await drag('.lane-cell[data-lane="1"][data-col="open"]');
    await page.waitForFunction(n => {
      const c = document.querySelector(`.lanes [data-task="${n}"]`);
      return c && c.parentElement.getAttribute('data-lane') === '1' && !c.classList.contains('saving');
    }, number);
    await page.goto(board);
    if ((await laneOf()) !== '1') throw new Error('the new priority was not saved');
    if (errors.length) throw new Error('page errors: ' + errors.join('; '));
    console.log(JSON.stringify({ ok: true }));
  } catch (e) {
    console.log(JSON.stringify({ ok: false, error: String(e && e.message || e) }));
  } finally {
    await browser.close();
  }
})();
