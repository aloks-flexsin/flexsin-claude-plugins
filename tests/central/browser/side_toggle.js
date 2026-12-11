// The sidebar's menu button: on a wide screen it folds the sidebar to an icon rail and a reload keeps it; on a phone it
// opens the sidebar as a drawer that Esc closes. Usage: node side_toggle.js <base url> <email> <password>
// Prints one JSON line: {"ok": true} or {"ok": false, "error": "..."}; exits 3 when Playwright or Chromium is missing.
let chromium;
try { ({ chromium } = require('playwright')); } catch (e) { console.log(JSON.stringify({ skip: 'no playwright' })); process.exit(3); }
const [base, email, password] = process.argv.slice(2);

(async () => {
  let browser;
  try { browser = await chromium.launch(); } catch (e) { console.log(JSON.stringify({ skip: 'no chromium' })); process.exit(3); }
  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', e => errors.push(String(e)));
    await page.goto(base + '/signin');
    await page.fill('input[name=email]', email);
    await page.fill('input[name=password]', password);
    await Promise.all([page.waitForURL(u => !String(u).includes('/signin')), page.click('main form button[type=submit]')]);
    await page.goto(base + '/my');
    const width = () => page.locator('#side').evaluate(el => el.getBoundingClientRect().width);
    const wide = await width();
    await page.click('[data-side-toggle]');
    await page.waitForFunction(() => document.documentElement.classList.contains('side-rail'));
    await page.waitForTimeout(300);                                  // the width animates
    if (!((await width()) < wide / 2)) throw new Error('the rail is not narrower than the sidebar');
    if ((await page.getAttribute('[data-side-toggle]', 'aria-expanded')) !== 'false') throw new Error('aria-expanded should be false');
    await page.reload();
    if (!(await page.evaluate(() => document.documentElement.classList.contains('side-rail')))) throw new Error('the rail was not remembered');
    await page.click('[data-side-toggle]');                         // back to the full sidebar for the next run
    await page.waitForFunction(() => !document.documentElement.classList.contains('side-rail'));

    await page.setViewportSize({ width: 390, height: 800 });
    await page.reload();
    if (await page.locator('#side').isVisible()) throw new Error('the drawer is open before the button is pressed');
    await page.click('[data-side-toggle]');
    await page.waitForFunction(() => document.body.classList.contains('side-open'));
    await page.waitForTimeout(300);
    if (!(await page.locator('#side a').first().isVisible())) throw new Error('the drawer did not open');
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => !document.body.classList.contains('side-open'));
    const focused = await page.evaluate(() => document.activeElement && document.activeElement.hasAttribute('data-side-toggle'));
    if (!focused) throw new Error('focus did not return to the menu button');
    if (errors.length) throw new Error('page errors: ' + errors.join('; '));
    console.log(JSON.stringify({ ok: true }));
  } catch (e) {
    console.log(JSON.stringify({ ok: false, error: String(e && e.message || e) }));
  } finally {
    await browser.close();
  }
})();
