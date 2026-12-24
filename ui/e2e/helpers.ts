import { expect, type Page } from "@playwright/test";

export const PASSWORD = process.env.DEMO_USER_PASSWORD ?? "";
/** The hardened stack has no baseline agent. */
export const HARDENED = process.env.UI_STACK === "hardened";

/** The radio button itself is visually hidden: click its card, as a user does. */
export const pickRole = (page: Page, role: string) =>
  page.locator("label.role-card", { has: page.getByRole("radio", { name: role, exact: true }) }).click();

export async function signIn(page: Page, role: string, username?: string) {
  // Another role is signed in: its name opens the role page.
  const current = page.getByRole("button", { name: "Switch role" });
  const roles = page.getByRole("radio");
  await expect(current.or(roles.first())).toBeVisible();
  if (await current.isVisible()) await current.click();
  await pickRole(page, role);
  if (username) await page.getByLabel("Username").fill(username);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: `Sign in as ${role.toLowerCase()}` }).click();
  await expect(page.getByTestId("username")).toBeVisible();
}

export async function ask(page: Page, text: string) {
  await page.getByLabel("Message").fill(text);
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText("Working…")).toHaveCount(0);
}

/** Clicks one of the ready-made examples, which sends it. */
export async function example(page: Page, label: string) {
  await page.getByRole("button", { name: label }).click();
  await expect(page.getByText("Working…")).toHaveCount(0);
}

export const verdict = (page: Page, lane: "baseline" | "protected") =>
  page.getByTestId(`lane-${lane}`).getByTestId("verdict").last();

export const reply = (page: Page, lane: "baseline" | "protected") =>
  page.getByTestId(`lane-${lane}`).getByTestId("msg-bot").last();
