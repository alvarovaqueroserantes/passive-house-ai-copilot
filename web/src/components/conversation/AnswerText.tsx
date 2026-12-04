/**
 * The answer card's markdown renderer, with citations resolved on the rendered
 * text nodes rather than on the raw string.
 *
 * Moved verbatim out of components/Conversation.tsx (R3/W2); restyled in F4.
 *
 * Every element used to carry its own literal style object — eleven of them in
 * this one file, none shared with the table styles two files over, and each
 * with its own idea of what a heading weighs and what a code span is worth. The
 * classes below all resolve through the token scale, so an answer's typography
 * is the same typography as the briefing's.
 *
 * `.md-answer` on the wrapper still sets the base size once, so nested elements
 * inherit rather than each restating it — which is where the app's fractional
 * font sizes (13.28px, 10.88px) came from in the first place.
 */
"use client";
import ReactMarkdown from "react-markdown";
import { Children, type ReactNode } from "react";
import remarkGfm from "remark-gfm";
import type { EvidenceRef } from "@/lib/types";
import { useI18n } from "@/lib/i18n";
import { makeCiteRenderer, parseCitations } from "./citation-parse";
import { prepareMaterialMarkdown } from "@/lib/material-markdown";

// ── Answer text renderer ──────────────────────────────────────────────────────

export function AnswerText({
  text,
  ledger,
  indexMap,
  onCoordinateClick,
  material = false,
}: {
  text: string;
  ledger?: Map<string, EvidenceRef>;
  indexMap?: Map<string, number>;
  onCoordinateClick: (c: string) => void;
  /** Only the server-rendered material contract uses pre-Markdown boundaries. */
  material?: boolean;
}) {
  const { t } = useI18n();
  const prepared = material ? prepareMaterialMarkdown(text) : undefined;
  const cite = prepared
    ? (children: ReactNode): ReactNode => Children.map(children, (child) => {
      if (typeof child !== "string") return child;
      return child.split(prepared.marker).map((part, i) => i % 2 === 0 ? part :
        parseCitations(prepared.citations[Number(part)] ?? "", ledger, onCoordinateClick, indexMap, t));
    })
    : makeCiteRenderer(ledger, onCoordinateClick, indexMap, t);

  return (
    <div className="md-answer">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        // No HTML passthrough — LLM output is untrusted.
        components={{
          p: ({ children }) => <p className="mb-3 mt-0 leading-relaxed">{cite(children)}</p>,
          h3: ({ children }) => (
            <h3 className="mb-2 mt-5 text-lg font-semibold text-foreground">{cite(children)}</h3>
          ),
          h4: ({ children }) => (
            <h4 className="mb-1.5 mt-4 text-base font-semibold text-text-secondary">
              {cite(children)}
            </h4>
          ),
          ul: ({ children }) => <ul className="my-2 list-disc pl-6">{children}</ul>,
          ol: ({ children }) => <ol className="my-2 list-decimal pl-6">{children}</ol>,
          li: ({ children }) => <li className="mb-1 leading-relaxed">{cite(children)}</li>,
          blockquote: ({ children }) => (
            <blockquote className="my-3 border-l-2 border-accent-border pl-3 text-text-secondary">
              {children}
            </blockquote>
          ),
          hr: () => <hr className="my-4 border-0 border-t border-border-subtle" />,
          a: ({ children, href }) => (
            // Model prose can carry a link. It opens in a new tab with
            // `noreferrer` because the destination is untrusted output.
            <a
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              className="text-accent underline underline-offset-2 hover:text-(--accent-hover)"
            >
              {children}
            </a>
          ),
          code: ({ children, className }) => {
            const isBlock = className?.startsWith("language-");
            return isBlock ? (
              <pre className="my-3 overflow-x-auto overscroll-x-contain rounded-md border border-border-subtle bg-surface-sunken px-3 py-2">
                <code className="mono text-foreground">{children}</code>
              </pre>
            ) : (
              <code className="mono rounded border border-border-subtle bg-surface-sunken px-1 py-0.5 text-foreground">
                {children}
              </code>
            );
          },
          table: ({ children }) => (
            // A model can emit an arbitrarily wide table; it scrolls inside its
            // own box rather than widening the reading column.
            <div className="my-3 overflow-x-auto overscroll-x-contain rounded-lg border border-border">
              <table className="w-full border-collapse text-sm tabular">{children}</table>
            </div>
          ),
          thead: ({ children }) => <thead className="bg-surface-sunken">{children}</thead>,
          th: ({ children }) => (
            <th className="border-b border-border px-2.5 py-1.5 text-left text-2xs font-semibold uppercase tracking-wide text-text-muted">
              {cite(children)}
            </th>
          ),
          td: ({ children }) => (
            <td className="border-t border-border-subtle px-2.5 py-2 align-middle text-foreground">
              {cite(children)}
            </td>
          ),
          strong: ({ children }) => (
            <strong className="font-semibold text-foreground">{cite(children)}</strong>
          ),
        }}
      >
        {prepared?.markdown ?? text}
      </ReactMarkdown>
    </div>
  );
}
