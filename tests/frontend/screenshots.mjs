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
if (problems.length) {
  console.error(problems.join("\n"));
  server.close();
  process.exit(1);
}
server.close();
console.log(`Screenshots written to ${OUT}`);
