import { expect, test } from "@playwright/test";

test("mobile layout, keyboard navigation, theme persistence and cancellation", async ({ page }, testInfo) => {
  await page.goto("/app/register");
  await page.getByLabel("Username").fill("mobile_" + Date.now());
  await page.getByLabel("Password", { exact: true }).fill("workbench-password");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  const theme = await page.locator("html").getAttribute("data-theme");
  await page.getByRole("button", { name: theme === "dark" ? "Switch to light theme" : "Switch to dark theme" }).click();
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", theme === "dark" ? "light" : "dark");
  await page.getByRole("button", { name: "Expand navigation" }).click();
  await expect(page.getByRole("navigation", { name: "Workspace", exact: true })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("navigation", { name: "Workspace", exact: true })).not.toBeVisible();
  await page.getByRole("main").getByRole("link", { name: "New research" }).click();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(await page.evaluate(() => window.innerWidth));
  await page.getByLabel("Research question").fill("Mobile session");
  await page.getByRole("radio", { name: /Quick/ }).check();
  await page.screenshot({ path: testInfo.outputPath("mobile-composer.png"), fullPage: true });
  await page.getByRole("button", { name: "Start research" }).click();
  await expect(page.getByRole("heading", { name: "Review the research plan" })).toBeVisible();
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Cancel research" }).click();
  await expect(page.getByText("Research cancelled", { exact: true }).first()).toBeVisible();
});
