/**
 * The demo walkthrough (spec §18): Register Source -> Ingest -> Validate -> Transform ->
 * Load Warehouse -> View Analytics -> Monitor Pipeline -> Recover from Failure.
 * Recorded as a video: npm run demo:record  (then see docs/demo/).
 * It runs a REAL incremental load against your local stack.
 */
import { expect, test, type Page } from "@playwright/test";
import { login } from "./helpers";

const pause = (page: Page, ms = 1600) => page.waitForTimeout(ms);

async function caption(page: Page, text: string) {
  await page.evaluate((t) => {
    let el = document.getElementById("demo-caption");
    if (!el) {
      el = document.createElement("div");
      el.id = "demo-caption";
      el.style.cssText = "position:fixed;left:50%;bottom:28px;transform:translateX(-50%);z-index:9999;" +
        "background:rgba(15,23,42,.92);color:#fff;padding:12px 22px;border-radius:12px;font:500 16px Inter,system-ui;" +
        "box-shadow:0 10px 30px rgba(0,0,0,.25);max-width:80vw;text-align:center";
      document.body.appendChild(el);
    }
    el.textContent = t;
  }, text);
}

test("CommerceLake end-to-end demo", async ({ page }) => {
  test.setTimeout(240_000);
  await page.goto("/login");
  await caption(page, "CommerceLake — e-commerce data platform. Sign in with a role-based account.");
  await pause(page, 2200);
  await login(page, "admin");
  await caption(page, "Overview: revenue from the warehouse + live platform health");
  await pause(page, 3000);

  await page.goto("/sources");
  await caption(page, "1 · Sources: a CSV folder and a REST API. Secrets are never stored, only env var names.");
  await pause(page, 2200);
  await page.getByRole("button", { name: "Test connection" }).last().click();
  await caption(page, "Test the connection — no data is read during a test");
  await pause(page, 2400);
  await page.getByRole("button", { name: "Configure ingestion" }).last().click();
  await caption(page, "2 · Configure ingestion: datasets (parents auto-selected), default mode, schedule");
  await pause(page, 3000);
  await page.getByRole("button", { name: "Cancel" }).click();

  await page.goto("/pipelines");
  await caption(page, "3 · Run the pipeline: incremental load → validate → atomic warehouse build");
  await pause(page);
  await page.getByRole("button", { name: "Run pipeline" }).click();
  await pause(page, 2200);
  await page.getByRole("dialog").getByRole("button", { name: "Start" }).click();
  await caption(page, "Every dataset is loaded in one transaction and validated before the checkpoint moves");
  await pause(page, 6000);
  await page.getByRole("radio", { name: "Warehouse builds" }).click();
  await caption(page, "The dbt build: 19 models, 65 tests. Swapped in only if every test passes.");
  await pause(page, 3500);
  await page.getByRole("radio", { name: "Ingestion runs" }).click();
  await page.locator("tbody tr").first().click();
  await caption(page, "4 · Monitor: each run shows its steps, counts, validation and checkpoint");
  await pause(page, 3500);
  await page.keyboard.press("Escape");

  await page.goto("/quality");
  await caption(page, "5 · Data quality: rule results and quarantined records with the exact reason");
  await pause(page, 3500);

  await page.goto("/sales");
  await caption(page, "6 · Sales dashboard: KPIs vs the prior period, all from warehouse models");
  await pause(page, 3000);
  await page.getByLabel("Reporting period").selectOption("12m");
  await pause(page, 1500);
  await page.getByLabel("Customer segment").selectOption("vip");
  await caption(page, "Filters update every number; the CSV export uses the same filters");
  await pause(page, 3000);
  await page.getByRole("button", { name: "Export CSV" }).click();
  await pause(page, 2000);
  await page.keyboard.press("Escape");
  await page.mouse.click(10, 10);

  await page.goto("/customers");
  await caption(page, "7 · Customers: new vs returning, repeat purchase rate and cohort retention");
  await pause(page, 2500);
  await page.mouse.wheel(0, 800);
  await pause(page, 3000);

  await page.goto("/explorer");
  await caption(page, "8 · Dataset explorer: read-only SQL as a database role that can only SELECT");
  await page.getByRole("button", { name: "Refund reasons" }).click();
  await pause(page, 3000);
  await page.getByLabel("SQL query").fill("drop table fact_orders");
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await caption(page, "Writes are refused — by the text check and, underneath, by the database role");
  await pause(page, 3000);

  await page.goto("/monitoring");
  await caption(page, "9 · Monitoring: freshness per dataset, alerts (log/webhook), checkpoints");
  await pause(page, 3500);

  await page.goto("/pipelines?status=failed");
  await page.getByLabel("Status").selectOption("failed");
  await caption(page, "10 · Recover from failure: open a failed run — the error, the failed step, nothing half-written");
  await pause(page, 2000);
  const failed = page.locator("tbody tr").first();
  if (await failed.count()) {
    await failed.click();
    await pause(page, 3500);
    const retry = page.getByRole("button", { name: "Retry run" });
    if (await retry.isEnabled()) {
      await caption(page, "Retry reads from the same checkpoint — no lost or duplicated records");
      await retry.click();
      await expect(page.getByText(/Retry succeeded|Retry failed again|Retry not possible/)).toBeVisible({ timeout: 60_000 });
      await pause(page, 3500);
    } else {
      await caption(page, "This run was already recovered by a later successful run — history is kept");
      await pause(page, 3500);
    }
  }
  await caption(page, "Source → Ingest → Validate → Transform → Warehouse → Analytics → Monitor → Recover ✓");
  await pause(page, 3500);
});
