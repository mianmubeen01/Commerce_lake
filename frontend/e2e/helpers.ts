import type { Page } from "@playwright/test";

export const PASSWORD = process.env.E2E_PASSWORD ?? "Demo-Password-2026!";
export const USERS = {
  admin: process.env.E2E_ADMIN ?? "demo.admin@example.com",
  operator: process.env.E2E_OPERATOR ?? "demo.operator@example.com",
  viewer: process.env.E2E_VIEWER ?? "demo.viewer@example.com",
};

export async function login(page: Page, role: keyof typeof USERS = "admin", next = "/") {
  await page.goto(`/login?next=${encodeURIComponent(next)}`);
  await page.getByLabel("Email").fill(USERS[role]);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: /sign in/i }).click();
  const path = next.split("?")[0];
  await page.waitForURL((url) => url.pathname === path);
}
