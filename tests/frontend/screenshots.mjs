// Render the IHP card harness with Playwright and save the screenshots of the user guide
// (#329). Also fails when the card overflows horizontally or logs an error.
//
// Usage: node tests/frontend/screenshots.mjs [output directory]
// Needs Playwright with a Chromium browser.

import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { extname, join, normalize, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const { chromium } = require("playwright");

const ROOT = resolve(fileURLToPath(import.meta.url), "../../..");
const OUT = resolve(process.argv[2] || join(ROOT, "docs/users/images"));
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".png": "image/png" };

const server = createServer(async (req, res) => {
  const path = normalize(join(ROOT, decodeURIComponent(new URL(req.url, "http://x").pathname)));
  if (!path.startsWith(ROOT)) return res.writeHead(403).end();
  try {
    const body = await readFile(path);
    res.writeHead(200, { "content-type": TYPES[extname(path)] || "application/octet-stream" });
    res.end(body);
  } catch {
    res.writeHead(404).end();
  }
});
await new Promise((ok) => server.listen(0, "127.0.0.1", ok));
const base = `http://127.0.0.1:${server.address().port}/tests/frontend/harness/index.html`;

const shots = [
  { name: "card-desktop-en", query: "lang=en&width=1100", viewport: { width: 1140, height: 900 } },
  { name: "card-phone-fr-dark", query: "lang=fr&theme=dark&width=390", viewport: { width: 414, height: 900 }, phone: true },
  { name: "card-details-en", query: "lang=en&width=1100", viewport: { width: 1140, height: 900 }, details: true },
  { name: "card-editor-en", query: "lang=en&width=560&editor=1", viewport: { width: 640, height: 700 }, editor: true },
];

const browser = await chromium.launch();
const problems = [];
try {
  for (const shot of shots) {
    const page = await browser.newPage({ viewport: shot.viewport, deviceScaleFactor: 2 });
    page.on("pageerror", (err) => problems.push(`${shot.name}: ${err.message}`));
    page.on("console", (msg) => msg.type() === "error" && problems.push(`${shot.name}: ${msg.text()}`));
    await page.goto(`${base}?${shot.query}`);
    await page.waitForFunction(() =>
      window.ihpCard?.shadowRoot?.querySelector("section table, section ul.cycles"),
    );
    await page.waitForTimeout(300);
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    if (overflow > 0) problems.push(`${shot.name}: horizontal overflow of ${overflow}px`);
    if (shot.details) {
      await page.evaluate(() => window.ihpCard.shadowRoot.querySelector("tr.row").click());
      await page.waitForFunction(
        () => window.ihpCard.shadowRoot.querySelector("#details dl.values"),
      );
      await page.waitForTimeout(300);
      await page.screenshot({ path: join(OUT, `${shot.name}.png`) });
    } else if (shot.editor) {
      await page.locator("#editor").screenshot({ path: join(OUT, `${shot.name}.png`) });
    } else {
      await page.locator("#mount").screenshot({ path: join(OUT, `${shot.name}.png`) });
    }
    await page.close();
  }
} finally {
  await browser.close();
}
// On a phone, the buttons of the details stay above the system navigation bar and the details
// open again after the page was left while they were shown
{
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 390, height: 700 }, hasTouch: true, isMobile: true });
  page.on("pageerror", (err) => problems.push(`phone details: ${err.message}`));
  await page.goto(`${base}?lang=fr&width=370`);
  await page.waitForFunction(() => window.ihpCard?.shadowRoot?.querySelector("section table, section ul.cycles"));
  const open = () => page.evaluate(() => window.ihpCard.shadowRoot.querySelector("#cycles tr.row, #cycles ul.cycles li [data-action], #cycles ul.cycles li").click());
  const shown = () => page.evaluate(() => window.ihpCard.shadowRoot.querySelector("#details").matches(":modal"));
  await open();
  await page.waitForTimeout(400);
  const gap = await page.evaluate(() => {
    const buttons = [...window.ihpCard.shadowRoot.querySelectorAll("#details .actions button")];
    return window.innerHeight - Math.max(...buttons.map((b) => b.getBoundingClientRect().bottom));
  });
  if (gap < 48) problems.push(`phone details: the buttons end ${gap}px above the bottom, under a 48px navigation bar`);
  if (process.env.IHP_PHONE_SHOT) await page.screenshot({ path: process.env.IHP_PHONE_SHOT });
  await page.evaluate(() => {
    const parent = window.ihpCard.parentNode;
    window.ihpCard.remove();
    parent.append(window.ihpCard);
  });
  await page.waitForTimeout(200);
  if (await page.evaluate(() => window.ihpCard.shadowRoot.querySelector("#details").open)) problems.push("phone details: still open after leaving the page");
  await open();
  await page.waitForTimeout(300);
  if (!(await shown())) problems.push("phone details: they do not open again after leaving the page");
  await browser.close();
}
// Excluding the cycles stored in an older format takes one click and relearns
{
  const checkBrowser = await chromium.launch();
  const page = await checkBrowser.newPage();
  await page.goto(`${base}?lang=en`);
  await page.waitForFunction(() => window.ihpCard?.shadowRoot?.querySelector("[data-action=exclude-outdated]"));
  await page.evaluate(() => window.ihpCard.shadowRoot.querySelector("[data-action=exclude-outdated]").click());
  await page.waitForFunction(() => window.ihpCard.shadowRoot.querySelector(".banner.info"), null, { timeout: 5000 })
    .catch(() => problems.push("exclude-outdated: the excluded banner did not appear"));
  const left = await page.evaluate(() => !!window.ihpCard.shadowRoot.querySelector("[data-action=exclude-outdated]"));
  if (left) problems.push("exclude-outdated: cycles in an older format are still pending");
  await checkBrowser.close();
}
// Navigation, hover, sensor history, full screen and the cycles of an hour (#329 follow-up)
{
  const checkBrowser = await chromium.launch();
  const expect = (ok, message) => ok || problems.push(message);
  const card = (page, fn, arg) => page.evaluate(fn, arg);
  const page = await checkBrowser.newPage({ viewport: { width: 1140, height: 1000 } });
  await page.goto(`${base}?lang=en`);
  await page.waitForFunction(() => window.ihpCard?.shadowRoot?.querySelector('[data-chart="timeline"] svg'));
  const moreInfo = await card(page, () => new Promise((ok) => {
    window.addEventListener("hass-more-info", (e) => ok(e.detail.entityId), { once: true });
    window.ihpCard.shadowRoot.querySelector('[data-action="more-info"]').click();
  }));
  expect(moreInfo === "sensor.bedroom_next_schedule_time", `more-info: opened ${moreInfo}`);
  const svgBox = (chart) => card(page, (key) => {
    const r = window.ihpCard.shadowRoot.querySelector(`[data-chart="${key}"] svg`).getBoundingClientRect();
    return { x: r.x, y: r.y, w: r.width, h: r.height };
  }, chart);
  const timeline = await svgBox("timeline");
  await page.mouse.move(timeline.x + timeline.w * 0.6, timeline.y + timeline.h * 0.5);
  const tip = await card(page, () => window.ihpCard.shadowRoot.querySelector('[data-chart="timeline"] .tip')?.innerText || "");
  expect(/Room .*°C/.test(tip), `hover: no room temperature in the readout (${tip})`);
  const rows = () => card(page, () => window.ihpCard.shadowRoot.querySelectorAll("#cycles tr.row").length);
  const inPeriod = await rows();
  await card(page, () => window.ihpCard.shadowRoot.querySelector('[data-action="scope"][data-scope="all"]').click());
  expect((await rows()) > inPeriod, "cycles: the whole history did not list more cycles than the period");
  const pressed = await card(page, () =>
    [...window.ihpCard.shadowRoot.querySelectorAll('[data-action="scope"][aria-pressed="true"]')].map((b) => b.innerText));
  expect(pressed.join() === "Whole history", `cycles: the scope shown is ${pressed}`);
  await card(page, () => [...window.ihpCard.shadowRoot.querySelectorAll("#cycles tr.row")]
    .find((r) => r.innerText.includes("Warmed abnormally fast"))?.click());
  const peak = await card(page, () => window.ihpCard.shadowRoot.querySelector("#details dl.values")?.innerText || "");
  expect(peak.includes("Limit of the room"), `abnormal warming: the details do not give the limit (${peak})`);
  if (process.env.IHP_ANOMALY_SHOT) await page.screenshot({ path: process.env.IHP_ANOMALY_SHOT });
  await card(page, () => window.ihpCard.shadowRoot.querySelector('#details [data-action="include"]').click());
  await page.waitForFunction(() => /You chose to learn/.test(window.ihpCard.shadowRoot.querySelector("#details").innerText), null, { timeout: 5000 })
    .catch(() => problems.push("abnormal warming: including it did not change the cycle"));
  expect(!(await card(page, () => !!window.ihpCard.shadowRoot.querySelector('#details [data-action="include"]'))), "abnormal warming: the button is still offered");
  expect(await card(page, () => !!window.ihpCard.shadowRoot.querySelector('#details [data-action="exclude"]')), "included cycle: it cannot be excluded");
  await card(page, () => window.ihpCard.shadowRoot.querySelector('#details [data-action="close-dialog"]').click());
  await card(page, () => window.ihpCard.shadowRoot.querySelector('[data-action="scope"][data-scope="period"]').click());
  await card(page, () => window.ihpCard.shadowRoot.querySelector('[data-action="nav"][data-direction="-1"]').click());
  await page.waitForFunction(() => window.ihpCard._anchor && window.ihpCard._data.history);
  const label = await card(page, () => window.ihpCard.shadowRoot.querySelector(".nav .date").innerText);
  expect(label.includes("→"), `navigation: previous period label is ${label}`);
  expect(await card(page, () => !!window.ihpCard.shadowRoot.querySelector('[data-action="today"]')), "navigation: no way back to now");
  const slopes = await svgBox("slopes");
  const viewWidth = await card(page, () => window.ihpCard._charts.get("slopes").width);
  const scale = slopes.w / viewWidth;
  const hourSlot = (viewWidth - 34 - 8) / 24;
  await page.mouse.click(slopes.x + (34 + hourSlot * 7.5) * scale, slopes.y + slopes.h / 2);
  const scope = await card(page, () => window.ihpCard.shadowRoot.querySelector(".scope.hour")?.innerText || "");
  expect(scope.includes("07:00"), `hour: clicking 07:00 did not list its cycles (${scope})`);
  await card(page, () => window.ihpCard.shadowRoot.querySelector('[data-action="zoom"][data-zoom="timeline"]').click());
  const zoomed = await card(page, () => {
    const dialog = window.ihpCard.shadowRoot.getElementById("zoom");
    return dialog.open && !!dialog.querySelector('[data-chart="timeline-zoom"] svg');
  });
  expect(zoomed, "full screen: the timeline did not open full screen");
  await page.close();
  const phone = await checkBrowser.newPage({ viewport: { width: 414, height: 900 } });
  await phone.goto(`${base}?lang=en&width=390`);
  await phone.waitForFunction(() => window.ihpCard?.shadowRoot?.querySelector('[data-chart="timeline"] svg'));
  const days = await phone.evaluate(() => window.ihpCard._days);
  expect(days === 1, `phone: the timeline shows ${days} days by default`);
  await checkBrowser.close();
}
// Learning again from the history, keeping or forgetting the older cycles (#352)
{
  const checkBrowser = await chromium.launch();
  const expect = (ok, message) => ok || problems.push(message);
  const page = await checkBrowser.newPage({ viewport: { width: 414, height: 800 }, deviceScaleFactor: 2 });
  page.on("pageerror", (err) => problems.push(`relearn: ${err.message}`));
  await page.goto(`${base}?lang=fr&width=390`);
  await page.waitForFunction(() => window.ihpCard?.shadowRoot?.querySelector('[data-action="relearn"]'));
  for (const forget of [false, true]) {
    await page.evaluate(() => { window.ihpRelearn = null; });
    await page.evaluate(() => window.ihpCard.shadowRoot.querySelector('[data-action="relearn"]').click());
    const text = await page.evaluate(() => window.ihpCard.shadowRoot.getElementById("confirm").innerText);
    expect(/perdus définitivement/.test(text), `relearn: the loss is not announced (${text})`);
    if (forget) await page.evaluate(() => window.ihpCard.shadowRoot.querySelector("#confirm [name=forget]").click());
    if (forget && process.env.IHP_RELEARN_SHOT) await page.screenshot({ path: process.env.IHP_RELEARN_SHOT });
    await page.evaluate(() => window.ihpCard.shadowRoot.querySelector('[data-action="confirm-relearn"]').click());
    await page.waitForFunction(() => window.ihpRelearn && !window.ihpCard._busy, null, { timeout: 5000 })
      .catch(() => problems.push("relearn: no request sent"));
    const sent = await page.evaluate(() => window.ihpRelearn?.forget);
    expect(sent === forget, `relearn: asked to forget ${forget}, sent ${sent}`);
  }
  await checkBrowser.close();
}
// Switching the cycle list to a detection mode run live, and comparing the modes (#351)
{
  const checkBrowser = await chromium.launch();
  const expect = (ok, message) => ok || problems.push(message);
  const page = await checkBrowser.newPage({ viewport: { width: 1140, height: 1400 }, deviceScaleFactor: 2 });
  page.on("pageerror", (err) => problems.push(`compare: ${err.message}`));
  await page.goto(`${base}?lang=en&width=1100`);
  await page.waitForFunction(() => window.ihpCard?.shadowRoot?.querySelector('[data-action="source"][data-source="rise_fit"]'));
  await page.evaluate(() => window.ihpCard.shadowRoot.querySelector('[data-action="source"][data-source="rise_fit"]').click());
  await page.waitForFunction(() => window.ihpCard.shadowRoot.querySelector("#cycles .comparison tbody tr"), null, { timeout: 5000 })
    .catch(() => problems.push("compare: the comparison of the modes did not appear"));
  const modes = await page.evaluate(() =>
    [...window.ihpCard.shadowRoot.querySelectorAll("#cycles .comparison tbody tr td:first-child")].map((td) => td.innerText),
  );
  expect(modes.length === 2, `compare: ${modes.length} modes compared`);
  expect(!(await page.evaluate(() => !!window.ihpCard.shadowRoot.querySelector(".banner"))), "compare: older-format banner shown in live mode");
  await page.locator("#cycles").screenshot({ path: join(OUT, "card-compare-en.png") });
  await page.evaluate(() => window.ihpCard.shadowRoot.querySelector("#cycles tr.row").click());
  await page.waitForFunction(() => window.ihpCard.shadowRoot.querySelector("#details dl.values"));
  const details = await page.evaluate(() => window.ihpCard.shadowRoot.getElementById("details").innerText);
  expect(details.includes("RMSE"), "compare: the fit quality is missing from the details");
  expect(!(await page.evaluate(() => !!window.ihpCard.shadowRoot.querySelector('#details [data-action="exclude"]'))),
    "compare: a cycle detected live can be excluded");
  await page.evaluate(() => window.ihpCard.shadowRoot.getElementById("details").close());
  // Learning from the rise fit, after a confirmation (#351)
  const arrivals = await page.evaluate(() => window.ihpCard.shadowRoot.querySelector("#cycles .comparison tbody").innerText);
  expect(/81 %/.test(arrivals), `compare: no confidence per mode (${arrivals})`);
  await page.evaluate(() => window.ihpCard.shadowRoot.querySelector('[data-action="learn-mode"][data-mode="rise_fit"]').click());
  await page.evaluate(() => window.ihpCard.shadowRoot.querySelector('[data-action="confirm-learn-mode"]').click());
  await page.waitForFunction(() => window.ihpCard._instance?.detection?.learning_mode === "rise_fit", null, { timeout: 5000 })
    .catch(() => problems.push("compare: the learning mode did not change"));
  await page.waitForFunction(() => !window.ihpCard.shadowRoot.querySelector('[data-action="learn-mode"][data-mode="rise_fit"]'), null, { timeout: 5000 })
    .catch(() => problems.push("compare: the rise fit is still offered once learned from"));
  const stored = await page.evaluate(() => window.ihpCard.shadowRoot.querySelector('[data-action="source"][data-source="stored"]').innerText);
  expect(stored.includes("Rise fit"), `compare: the learned source does not name its mode (${stored})`);
  await page.evaluate(() => window.ihpCard.shadowRoot.querySelector('[data-action="source"][data-source="stored"]').click());
  expect(!(await page.evaluate(() => !!window.ihpCard.shadowRoot.querySelector("#cycles .comparison"))), "compare: comparison left on the stored cycles");
  await checkBrowser.close();
}
if (problems.length) {
  console.error(problems.join("\n"));
  server.close();
  process.exit(1);
}
server.close();
console.log(`Screenshots written to ${OUT}`);
