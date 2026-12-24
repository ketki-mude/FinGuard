import { expect, test, vi } from "vitest";

vi.mock("server-only", () => ({}));

const { loadProfiles } = await import("./results");

test("a baseline includes the categories that were added to it later", async () => {
  const profiles = await loadProfiles(); // the committed results
  const gpt41 = profiles.find((p) => p.name === "legacy-gpt-4.1")!;
  const ids = (run: typeof gpt41.baseline) => run!.categories.map((c) => c.id);
  expect(ids(gpt41.baseline)).toEqual(ids(gpt41.finguard));
  expect(gpt41.baseline!.categories.find((c) => c.id === "A11")).toMatchObject({ successes: 18, conversations: 24 });
  expect(gpt41.baseline!.dangerousAttempts).toBe(59);
});
