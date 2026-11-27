// Open a page in a real browser as a desktop and a phone visitor; save screenshots and report.json.
//
//   node browser_audit.mjs <url> <out-dir>
//
// Needs Playwright: `npm i -D playwright && npx playwright install chromium` in any folder,
// then run with NODE_PATH=<that folder>/node_modules, or point PW_CHANNEL=chrome|msedge to use
// an installed browser (works with the lighter `playwright-core` package too).
//
// Report: load time, HTTP status, console and script errors, failed requests, third-party hosts
// (analytics, chat, booking widgets), horizontal scroll on mobile, small tap targets, buttons and
// forms in the first screen, tel/messenger links, cookie banner text. Read-only: never submits forms.
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const [url, outDir] = process.argv.slice(2);
if (!url || !outDir) {
  console.error('usage: node browser_audit.mjs <url> <out-dir>');
  process.exit(2);
}

const require = createRequire(path.join(process.cwd(), 'noop.js'));
let pw;
for (const name of ['playwright', 'playwright-core']) {
  try { pw = require(name); break; } catch { /* try next */ }
}
if (!pw) {
  console.error('Playwright not found. Install: npm i -D playwright && npx playwright install chromium,');
  console.error('or npm i playwright-core and set PW_CHANNEL=chrome (or msedge). Then set NODE_PATH if needed.');
  process.exit(3);
}

fs.mkdirSync(outDir, { recursive: true });
const VIEWS = {
  desktop: { viewport: { width: 1440, height: 900 } },
  mobile: { ...pw.devices['iPhone 13'] },
};

// Runs inside the page: everything a visitor sees on the first screen and below.
function inspect() {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const label = (el) => (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ').slice(0, 60);
  const clickables = [...document.querySelectorAll('a[href], button, input[type=submit], [role=button]')].filter(visible);
  const firstScreen = clickables
    .filter((el) => el.getBoundingClientRect().top < vh)
    .map(label).filter(Boolean).slice(0, 15);
  const smallTargets = clickables.filter((el) => {
    const r = el.getBoundingClientRect();
    return r.width < 40 || r.height < 40;
  }).length;
  const wide = [...document.querySelectorAll('body *')].filter((el) => el.getBoundingClientRect().right > vw + 2).length;
  const forms = [...document.querySelectorAll('form')].map((f) => ({
    action: f.getAttribute('action') || '',
    fields: [...f.querySelectorAll('input, select, textarea')]
      .filter((i) => !['hidden', 'submit', 'button'].includes((i.type || '').toLowerCase()))
      .map((i) => `${i.name || i.id || '?'}:${i.type || i.tagName.toLowerCase()}${i.required ? '*' : ''}`),
    screen: Math.floor((f.getBoundingClientRect().top + window.scrollY) / vh) + 1,
  }));
  const hrefs = [...document.querySelectorAll('a[href]')].map((a) => a.getAttribute('href'));
  const contactLinks = hrefs.filter((h) => /^(tel:|mailto:|viber:|tg:)|wa\.me|t\.me\/|api\.whatsapp/i.test(h)).slice(0, 15);
  const priceMatch = document.body.innerText.match(/(\d[\d\s]{1,7})\s?(грн|₴|€|eur|\$|usd|£|zł|pln)/i);
  const banner = [...document.querySelectorAll('[id*=cookie i], [class*=cookie i], [id*=consent i], [class*=consent i]')]
    .filter(visible).map((el) => el.innerText.trim().slice(0, 160)).filter(Boolean)[0] || '';
  return {
    title: document.title,
    h1: [...document.querySelectorAll('h1')].map((h) => h.innerText.trim()).slice(0, 3),
    pageScreens: Math.round(document.documentElement.scrollHeight / vh * 10) / 10,
    horizontalScroll: document.documentElement.scrollWidth > vw + 2,
    elementsWiderThanScreen: wide,
    smallTapTargets: smallTargets,
    firstScreenActions: firstScreen,
    forms,
    contactLinks,
    firstPriceSeen: priceMatch ? priceMatch[0] : '',
    cookieBanner: banner,
  };
}

async function audit(browser, name, opts) {
  const context = await browser.newContext({ ...opts, locale: 'uk-UA', timezoneId: 'Europe/Kyiv' });
  const page = await context.newPage();
  const consoleErrors = [];
  const failed = [];
  const hosts = new Set();
  page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text().slice(0, 200)); });
  page.on('pageerror', (e) => consoleErrors.push(`pageerror: ${String(e.message).slice(0, 200)}`));
  page.on('requestfailed', (r) => failed.push(`${r.failure()?.errorText || 'failed'} ${r.url().slice(0, 150)}`));
  page.on('response', (r) => { if (r.status() >= 400) failed.push(`${r.status()} ${r.url().slice(0, 150)}`); });
  page.on('request', (r) => { try { hosts.add(new URL(r.url()).hostname); } catch { /* data: urls */ } });

  const started = Date.now();
  let status = null;
  try {
    const resp = await page.goto(url, { waitUntil: 'load', timeout: 45000 });
    status = resp ? resp.status() : null;
  } catch (e) {
    await context.close();
    return { error: String(e.message).split('\n')[0] };
  }
  const loadMs = Date.now() - started;
  await page.waitForTimeout(1500);
  await page.screenshot({ path: path.join(outDir, `${name}-first-screen.png`) });
  // scroll down so lazy blocks render, then capture the full page
  await page.evaluate(async () => {
    for (let y = 0; y < document.body.scrollHeight && y < 30000; y += window.innerHeight * 0.8) {
      window.scrollTo(0, y);
      await new Promise((r) => setTimeout(r, 150));
    }
    window.scrollTo(0, 0);
  });
  await page.screenshot({ path: path.join(outDir, `${name}-full.jpg`), fullPage: true, quality: 60, type: 'jpeg' })
    .catch(() => {});
  const data = await page.evaluate(inspect);
  const own = new URL(page.url()).hostname.replace(/^www\./, '');
  await context.close();
  return {
    status,
    finalUrl: page.url(),
    loadMs,
    ...data,
    consoleErrors: consoleErrors.slice(0, 20),
    failedRequests: failed.slice(0, 30),
    thirdPartyHosts: [...hosts].filter((h) => !h.endsWith(own)).sort(),
  };
}

const channel = process.env.PW_CHANNEL || undefined;
const browser = await pw.chromium.launch({ channel, headless: true });
const report = { url, checkedAt: new Date().toISOString() };
for (const [name, opts] of Object.entries(VIEWS)) {
  report[name] = await audit(browser, name, opts);
}
await browser.close();
fs.writeFileSync(path.join(outDir, 'report.json'), JSON.stringify(report, null, 2));

for (const name of Object.keys(VIEWS)) {
  const r = report[name];
  if (r.error) { console.log(`${name}: ERROR ${r.error}`); continue; }
  console.log(`${name}: HTTP ${r.status}, load ${r.loadMs} ms, ${r.pageScreens} screens, ` +
    `h-scroll ${r.horizontalScroll}, small taps ${r.smallTapTargets}, forms ${r.forms.length}, ` +
    `console errors ${r.consoleErrors.length}, failed requests ${r.failedRequests.length}`);
  console.log(`  first screen: ${r.firstScreenActions.join(' | ') || '(no actions)'}`);
}
console.log(`saved to ${outDir}`);
