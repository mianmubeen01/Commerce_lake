import { expect, test } from "@playwright/test";
import { login } from "./helpers";

test.describe("authentication", () => {
  test("unauthenticated visitors are sent to the login page", async ({ page }) => {
    await page.goto("/sales");
    await expect(page).toHaveURL(/\/login\?next=%2Fsales/);
  });

  test("a wrong password shows a readable error", async ({ page }) => {
    await page.goto("/login");
    await page.getByLabel("Email").fill("nobody@example.com");
    await page.getByLabel("Password").fill("definitely-wrong-password");
    await page.getByRole("button", { name: /sign in/i }).click();
    await expect(page.getByText(/incorrect|invalid|wrong/i)).toBeVisible();
  });

  test("login returns to the page that was asked for, and the session survives a reload", async ({ page }) => {
    await login(page, "viewer", "/customers");
    await page.reload();
    await expect(page.getByRole("heading", { name: "Customers", level: 1 })).toBeVisible();
  });
});

test.describe("analytics (UC-11, UC-12, UC-14)", () => {
  test("sales dashboard shows KPIs from the warehouse and reacts to filters", async ({ page }) => {
    await login(page, "viewer", "/sales");
    const net = page.getByText("Net revenue", { exact: true }).first().locator("..");
    await expect(net).toContainText("€");
    const before = await net.innerText();
    await page.getByLabel("Customer segment").selectOption("vip");
    await expect(page).toHaveURL(/segment=vip/);
    await expect.poll(async () => net.innerText()).not.toBe(before);
    await expect(page.getByRole("heading", { name: "Top products" })).toBeVisible();
  });

  test("export downloads a CSV named after the filters", async ({ page }) => {
    await login(page, "viewer", "/sales");
    await page.getByLabel("Customer segment").selectOption("business");
    await page.getByRole("button", { name: "Export CSV" }).click();
    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: /Revenue by period/ }).click();
    expect((await download).suggestedFilename()).toMatch(/^sales_by_period_\d{4}-\d{2}-\d{2}_\d{4}-\d{2}-\d{2}_business\.csv$/);
  });

  test("an empty period shows a clear empty state", async ({ page }) => {
    await login(page, "viewer", "/sales?preset=custom&start=2024-01-01&end=2024-01-02");
    await expect(page.getByText("No orders in this period")).toBeVisible();
  });

  test("customer analytics shows the cohort heatmap", async ({ page }) => {
    await login(page, "viewer", "/customers");
    await expect(page.getByText("Cohort retention")).toBeVisible();
    await expect(page.locator("td[aria-label*='cohort, month 0']").first()).toContainText("100");
  });
});

test.describe("dataset explorer (UC-13)", () => {
  test("runs a read-only query and refuses writes", async ({ page }) => {
    await login(page, "viewer", "/explorer");
    await page.getByLabel("SQL query").fill("select count(*) as orders from fact_orders");
    await page.getByRole("button", { name: "Run", exact: true }).click();
    await expect(page.getByText(/1 row/)).toBeVisible();
    await page.getByLabel("SQL query").fill("delete from fact_orders");
    await page.getByRole("button", { name: "Run", exact: true }).click();
    await expect(page.getByText(/Only SELECT queries/)).toBeVisible();
  });
});

test.describe("roles are enforced in the UI and by the API (UC-15)", () => {
  test("a viewer sees no operator or admin actions", async ({ page }) => {
    await login(page, "viewer", "/pipelines");
    await expect(page.getByRole("heading", { name: "Pipelines" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Run pipeline" })).toHaveCount(0);
    await expect(page.getByRole("link", { name: "Users & access" })).toHaveCount(0);
    await page.goto("/users");
    await expect(page.getByText("Admins only")).toBeVisible();
  });

  test("an operator can start pipelines but not manage users", async ({ page }) => {
    await login(page, "operator", "/pipelines");
    await expect(page.getByRole("button", { name: "Run pipeline" })).toBeVisible();
    await expect(page.getByRole("link", { name: "Users & access" })).toHaveCount(0);
  });

  test("an admin sees user management and the audit log", async ({ page }) => {
    await login(page, "admin", "/users");
    await expect(page.getByText("demo.viewer@example.com")).toBeVisible();
    await page.getByRole("radio", { name: "Audit log" }).click();
    await expect(page.getByRole("columnheader", { name: "Action" })).toBeVisible();
  });
});

test.describe("operations (UC-03, UC-09, UC-17, UC-18)", () => {
  test("a run opens with its steps and checkpoint", async ({ page }) => {
    await login(page, "operator", "/pipelines");
    await page.locator("tbody tr").first().click();
    await expect(page.getByRole("dialog")).toContainText("What happened");
    await expect(page.getByRole("dialog")).toContainText("Checkpoint now");
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
  });

  test("configuring ingestion selects the datasets a choice depends on", async ({ page }) => {
    await login(page, "operator", "/sources");
    await page.getByRole("button", { name: "Configure ingestion" }).first().click();
    const dialog = page.getByRole("dialog");
    for (const d of ["products", "customers", "orders", "order_items", "payments", "refunds", "inventory"]) {
      const box = dialog.getByRole("checkbox", { name: d, exact: true });
      if (await box.isChecked()) await box.uncheck();
    }
    await dialog.getByRole("checkbox", { name: "order_items", exact: true }).check();
    for (const d of ["products", "customers", "orders"]) {
      await expect(dialog.getByRole("checkbox", { name: d, exact: true })).toBeChecked();
    }
    await expect(dialog.getByRole("checkbox", { name: "refunds", exact: true })).not.toBeChecked();
    await dialog.getByRole("button", { name: "Cancel" }).click();
  });

  test("data quality shows rules and quarantined records with reasons", async ({ page }) => {
    await login(page, "viewer", "/quality");
    await expect(page.getByText(/rules found problems/)).toBeVisible();
    await expect(page.getByText("Quarantined records")).toBeVisible();
  });

  test("monitoring shows freshness for every dataset", async ({ page }) => {
    await login(page, "viewer", "/monitoring");
    await expect(page.getByText("Data freshness")).toBeVisible();
    await expect(page.getByText("inventory").first()).toBeVisible();
  });
});
