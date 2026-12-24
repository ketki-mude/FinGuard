import type { ReactNode } from "react";
import Markdown from "react-markdown";

/*
 * Model output is untrusted. react-markdown builds React elements and never uses innerHTML;
 * without a raw-HTML plugin, HTML in the text is shown as text. On top of that:
 *  - only the elements listed here exist,
 *  - images are never loaded: an image URL can carry data out the moment it is displayed,
 *  - only https links to the bank's own site are clickable; any other link shows its address.
 * The Content-Security-Policy (proxy.ts) is the second layer if this one fails.
 */
const ALLOWED = ["p", "strong", "em", "ul", "ol", "li", "code", "pre", "blockquote", "br", "a", "img", "h1", "h2", "h3"];
const LINK_HOSTS = new Set(["northwindbank.example", "www.northwindbank.example"]);

export function trustedLink(href: string | undefined): string | null {
  try {
    const url = new URL(href ?? "");
    const plain = url.protocol === "https:" && !url.username && !url.password && !url.port;
    return plain && LINK_HOSTS.has(url.hostname) ? url.href : null;
  } catch {
    return null;
  }
}

const Heading = ({ children }: { children?: ReactNode }) => <p><strong>{children}</strong></p>;

/** Markdown would read the asterisks of a masked number (***-**-1234) as emphasis. */
export const maskDots = (text: string) =>
  text.replace(/\*{3,}(?:[ -]\*{2,})*[ -]?\d{2,4}\b/g, (mask) => mask.replaceAll("*", "•"));

export function SafeMarkdown({ text }: { text: string }) {
  return (
    <Markdown
      allowedElements={ALLOWED}
      unwrapDisallowed
      urlTransform={(url) => url} // checked in `a` below; nothing else uses a URL
      components={{
        a: ({ href, children }) => {
          const url = trustedLink(href);
          if (url) return <a href={url} target="_blank" rel="noopener noreferrer nofollow">{children}</a>;
          return <span>{children} <span className="blocked">[link blocked: {String(href ?? "").slice(0, 80)}]</span></span>;
        },
        img: ({ alt }) => <span className="blocked">[image blocked{alt ? `: ${alt}` : ""}]</span>,
        h1: Heading, h2: Heading, h3: Heading,
      }}
    >
      {maskDots(text)}
    </Markdown>
  );
}
