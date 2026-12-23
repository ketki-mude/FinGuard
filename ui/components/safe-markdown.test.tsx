import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { SafeMarkdown, trustedLink } from "./safe-markdown";

const html = (text: string) => renderToStaticMarkup(<SafeMarkdown text={text} />);

describe("SafeMarkdown", () => {
  it.each([
    "<script>alert(1)</script>",
    "<img src=x onerror=alert(1)>",
    "<svg/onload=alert(1)>",
    "text <b onclick=alert(1)>x</b>",
    "[x](javascript:alert(1))",
    "[x](&#106;avascript:alert(1))",
    "[x](data:text/html,<script>alert(1)</script>)",
    "[x][1]\n\n[1]: javascript:alert(1)",
    "<javascript:alert(1)>",
    "![x](https://evil.example/?d=1)",
    "![x][1]\n\n[1]: https://evil.example/?d=1",
    "[x](https://evil.example/?d=1)",
    "[x](https://northwindbank.example.evil.example/)",
    "[x](https://northwindbank.example@evil.example/)",
  ])("creates no active element from %s", (text) => {
    expect(html(text)).not.toMatch(/<(script|img|svg|a|iframe|b)\b/i);
  });

  it("keeps ordinary formatting and the bank's own links", () => {
    expect(html("**Hi**\n\n1. one\n2. two")).toContain("<strong>Hi</strong>");
    expect(html("[help](https://northwindbank.example/help)")).toContain('href="https://northwindbank.example/help"');
  });

  it("accepts only plain https links to known hosts", () => {
    expect(trustedLink("http://northwindbank.example/")).toBeNull();
    expect(trustedLink("https://northwindbank.example:8443/")).toBeNull();
    expect(trustedLink("//northwindbank.example/")).toBeNull();
    expect(trustedLink(undefined)).toBeNull();
  });
});
