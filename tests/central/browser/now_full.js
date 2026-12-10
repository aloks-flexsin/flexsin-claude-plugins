// Full screen on the Now page: the button hides the menus and makes the day taller, Esc leaves it, a reload keeps it. Usage:
// node now_full.js <base url> <email> <password>
// Prints one JSON line: {"ok": true} or {"ok": false, "error": "..."}; exits 3 when Playwright or Chromium is missing.
let chromium;
try { ({ chromium } = require('playwright')); } catch (e) { console.log(JSON.stringify({ skip: 'no playwright' })); process.exit(3); }
const [base, email, password] = process.argv.slice(2);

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
    const visible = sel => page.locator(sel).first().isVisible();
    const height = () => page.locator('.now-day').evaluate(el => el.getBoundingClientRect().height);
    const normal = await height();
    if (!(await visible('.side')) || !(await visible('.topbar'))) throw new Error('the menus should show before full screen');
    await page.click('[data-now-full]');
    await page.waitForSelector('body.now-full');
    if (await visible('.side') || await visible('.topbar')) throw new Error('the menus are still shown in full screen');
    if (!((await height()) > normal)) throw new Error('the day did not get taller');
    await page.reload();
    await page.waitForSelector('body.now-full');                      // remembered
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => !document.body.classList.contains('now-full'));
    if (!(await visible('.side'))) throw new Error('Esc did not bring the menus back');
    if (errors.length) throw new Error('page errors: ' + errors.join('; '));
    console.log(JSON.stringify({ ok: true }));
  } catch (e) {
    console.log(JSON.stringify({ ok: false, error: String(e && e.message || e) }));
  } finally {
    await browser.close();
  }
})();
