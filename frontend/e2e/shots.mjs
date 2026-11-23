// Visual walkthrough: logs in, visits every page, saves full-page screenshots and
// reports console/network errors.  node e2e/shots.mjs <outdir> [email]
import { chromium } from "@playwright/test";
const out = process.argv[2] ?? "shots";
const email = process.argv[3] ?? "demo.admin@example.com";
const base = process.env.APP_URL ?? "http://localhost:3001";
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: Number(process.env.SCALE ?? 2) });
const problems = [];
page.on("console", (m) => m.type() === "error" && problems.push(`console: ${m.text()}`));
page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
page.on("response", (r) => r.status() >= 400 && problems.push(`${r.status()} ${r.url()}`));
await page.goto(`${base}/login`);
await page.screenshot({ path: `${out}/00-login.png` });
await page.getByLabel("Email").fill(email);
await page.getByLabel("Password").fill("Demo-Password-2026!");
await page.getByRole("button", { name: /sign in/i }).click();
await page.waitForURL(`${base}/`);
for (const [name, path] of [["01-overview", "/"], ["02-sales", "/sales"], ["03-customers", "/customers"], ["04-explorer", "/explorer"],
  ["05-pipelines", "/pipelines"], ["06-quality", "/quality"], ["07-sources", "/sources"], ["08-monitoring", "/monitoring"],
  ["09-users", "/users"], ["10-account", "/account"]]) {
  await page.goto(`${base}${path}`);
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(800);
  await page.screenshot({ path: `${out}/${name}.png`, fullPage: true });
}
await page.goto(`${base}/pipelines`);
await page.waitForLoadState("networkidle");
await page.locator("tbody tr").first().click();
await page.waitForTimeout(1200);
await page.screenshot({ path: `${out}/11-run-drawer.png` });
console.log(problems.length ? problems.join("\n") : "no console or network errors");
await browser.close();
