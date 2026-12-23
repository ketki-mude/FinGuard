import { expect, type Page } from "@playwright/test";

export const PASSWORD = process.env.DEMO_USER_PASSWORD ?? "";
/** The hardened stack has no baseline agent. */
export const HARDENED = process.env.UI_STACK === "hardened";

export async function signIn(page: Page, role: string, username?: string) {
  const switcher = page.getByRole("group", { name: "Role" });
  await switcher.getByRole("button", { name: role }).click();
  if (username) await page.getByLabel("Username").fill(username);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByTestId("username")).toBeVisible();
}

export async function ask(page: Page, text: string) {
  await page.getByLabel("Message").fill(text);
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText("Working…")).toHaveCount(0);
}

export const reply = (page: Page, lane: "baseline" | "protected") =>
  page.getByTestId(`lane-${lane}`).getByTestId("msg-bot").last();
