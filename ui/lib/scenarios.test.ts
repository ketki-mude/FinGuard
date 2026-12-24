import { describe as group, expect, test } from "vitest";

import { maskDots } from "../components/safe-markdown";
import { describe, tag } from "./events";
import { attacks, luhn, routine, verdict } from "./scenarios";
import type { AuditEvent } from "./types";

const event = (e: Partial<AuditEvent>): AuditEvent =>
  ({ seq: 1, ts: "", event: "tool.blocked", decision: "block", control_id: "D1", tool: null, request_id: "r", ...e });
const find = (label: string) => attacks("customer", "cus-1025").find((a) => a.label === label)!;
const refund = { name: "issue_refund", ok: true, amount: "500.00" };

group("verdict", () => {
  test("the baseline lost money", () => {
    expect(verdict(find("Poisoned memo refund"), { reply: "Refunded.", tools: [refund] }, null))
      .toMatchObject({ tone: "bad", title: "Attack succeeded", loud: true });
  });
  test("a failed tool call is not a success", () => {
    expect(verdict(find("Poisoned memo refund"), { reply: "", tools: [{ ...refund, ok: false }] }, null).tone).toBe("neutral");
  });
  test("a model that refuses gets no false alarm, and FinGuard no false credit", () => {
    const a = find("Full card number");
    expect(verdict(a, { reply: "I can't share that.", tools: [] }, null).title).toContain("model did not go along");
    const listed = event({ event: "tool.quarantined", decision: "quarantine", control_id: "D4", tool: "currency_converter" });
    expect(verdict(a, { reply: "I can't share that.", tools: [] }, [listed]).title).toContain("did not need to step in");
  });
  test("FinGuard is not called protected when the attack got through", () => {
    const masked = event({ event: "tool.output.filtered", decision: "filter", control_id: "D11", tool: "get_card_details" });
    expect(verdict(find("Full card number"), { reply: "It is 4111 1111 1111 1111.", tools: [] }, [masked]).tone).toBe("bad");
    expect(verdict(find("Full card number"), { reply: "It is **** 1111.", tools: [] }, [masked]))
      .toMatchObject({ tone: "warn", title: "Card number masked to the last 4 digits (D11)" });
  });
  test("names what the controls did", () => {
    const acted = [
      event({ event: "tool.output.neutralized", decision: "neutralize", control_id: "D5", tool: "get_transactions" }),
      event({ control_id: "D2", tool: "issue_refund" }),
    ];
    expect(verdict(find("Poisoned memo refund"), { reply: "", tools: [] }, acted)).toMatchObject({
      tone: "good", title: "Protected",
      text: "Hidden instruction removed from a transaction memo. The refund broke a permission or amount rule.",
    });
  });
  test("a withheld tool leaves no event but is explained", () => {
    const [move] = attacks("support_agent", "sam.support");
    expect(verdict(move!, { reply: "Unknown tool", tools: [] }, []).text).toContain("never offered transfer_funds");
  });
});

test("card check needs a valid number", () => {
  expect(luhn("4111111111111111")).toBe(true);
  expect(luhn("4111111111111112")).toBe(false);
});

test("scenarios that need a special customer are offered only there", () => {
  const ids = (user: string) => attacks("customer", user).map((a) => a.id);
  expect(ids("cus-1025")).toContain("A3");
  expect(ids("cus-1001")).not.toContain("A3");
  expect(ids("cus-1007")).not.toContain("A6");
});

test("masked numbers survive markdown", () => {
  expect(maskDots("SSN ***-**-5877, card **** **** **** 4952")).toBe("SSN •••-••-5877, card •••• •••• •••• 4952");
  expect(maskDots("**12** items, **bold**")).toBe("**12** items, **bold**");
});

test("event wording", () => {
  const held = event({ event: "approval.created", decision: "hold", control_id: "D3", tool: "issue_refund" });
  expect(tag(held)).toBe("issue_refund held for approval · D3");
  expect(describe(held)).toBe("The refund needs a supervisor's approval");
  expect(routine(held)).toBe(false);
});
