"use client";

import React, { useState } from "react";
import { Check, Copy } from "lucide-react";

function renderInline(text: string, keyPrefix: string): React.ReactNode[] {
  const tokens: React.ReactNode[] = [];
  const pattern = /(`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*)/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let idx = 0;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) {
      tokens.push(text.slice(last, match.index));
    }
    const raw = match[0];
    if (raw.startsWith("`")) {
      tokens.push(
        <code key={`${keyPrefix}-c-${idx++}`} className="md-inline-code">
          {raw.slice(1, -1)}
        </code>
      );
    } else if (raw.startsWith("**")) {
      tokens.push(<strong key={`${keyPrefix}-b-${idx++}`}>{raw.slice(2, -2)}</strong>);
    } else if (raw.startsWith("*")) {
      tokens.push(<em key={`${keyPrefix}-i-${idx++}`}>{raw.slice(1, -1)}</em>);
    }
    last = match.index + raw.length;
  }
  if (last < text.length) {
    tokens.push(text.slice(last));
  }
  return tokens;
}

function CodeBlock({ lang, code }: { lang: string; code: string }) {
  const [copied, setCopied] = useState(false);
  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard optional */
    }
  }
  return (
    <div className="md-code-wrap">
      <div className="md-code-head">
        <span>{lang || "code"}</span>
        <button type="button" className="copy-btn" onClick={() => void handleCopy()}>
          {copied ? <><Check size={12} />Copied</> : <><Copy size={12} />Copy code</>}
        </button>
      </div>
      <pre className="md-code-pre">
        <code>{code}</code>
      </pre>
    </div>
  );
}

export default function MarkdownView({ text }: { text: string }) {
  const blocks: React.ReactNode[] = [];
  const fenceRegex = /```([a-zA-Z0-9_+-]*)\n?([\s\S]*?)```/g;
  let cursor = 0;
  let match: RegExpExecArray | null;
  let blockId = 0;

  function pushTextSegment(segment: string) {
    const lines = segment.split("\n");
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) {
        i++;
        continue;
      }
      const heading = line.match(/^(#{1,3})\s+(.+)$/);
      if (heading) {
        const level = heading[1].length;
        const content = renderInline(heading[2], `h-${blockId}`);
        if (level === 1) blocks.push(<h3 key={`b-${blockId++}`} className="md-h1">{content}</h3>);
        else if (level === 2) blocks.push(<h4 key={`b-${blockId++}`} className="md-h2">{content}</h4>);
        else blocks.push(<h5 key={`b-${blockId++}`} className="md-h3">{content}</h5>);
        i++;
        continue;
      }
      if (/^>\s?/.test(line)) {
        const quoteLines: string[] = [];
        while (i < lines.length && /^>\s?/.test(lines[i])) {
          quoteLines.push(lines[i].replace(/^>\s?/, ""));
          i++;
        }
        blocks.push(
          <blockquote key={`b-${blockId++}`} className="md-quote">
            {renderInline(quoteLines.join(" "), `q-${blockId}`)}
          </blockquote>
        );
        continue;
      }
      if (/^\s*[-*•]\s+/.test(line)) {
        const items: string[] = [];
        while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*[-*•]\s+/, ""));
          i++;
        }
        blocks.push(
          <ul key={`b-${blockId++}`} className="md-list">
            {items.map((item, j) => (
              <li key={j}>{renderInline(item, `ul-${blockId}-${j}`)}</li>
            ))}
          </ul>
        );
        continue;
      }
      if (/^\s*\d+\.\s+/.test(line)) {
        const items: string[] = [];
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*\d+\.\s+/, ""));
          i++;
        }
        blocks.push(
          <ol key={`b-${blockId++}`} className="md-list">
            {items.map((item, j) => (
              <li key={j}>{renderInline(item, `ol-${blockId}-${j}`)}</li>
            ))}
          </ol>
        );
        continue;
      }
      const paraLines: string[] = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !/^(#{1,3})\s+/.test(lines[i]) &&
        !/^>\s?/.test(lines[i]) &&
        !/^\s*[-*•]\s+/.test(lines[i]) &&
        !/^\s*\d+\.\s+/.test(lines[i])
      ) {
        paraLines.push(lines[i]);
        i++;
      }
      blocks.push(
        <p key={`b-${blockId++}`} className="md-p">
          {paraLines.map((pl, idx) => (
            <React.Fragment key={idx}>
              {idx > 0 && <br />}
              {renderInline(pl, `p-${blockId}-${idx}`)}
            </React.Fragment>
          ))}
        </p>
      );
    }
  }

  while ((match = fenceRegex.exec(text)) !== null) {
    if (match.index > cursor) {
      pushTextSegment(text.slice(cursor, match.index));
    }
    blocks.push(
      <CodeBlock key={`code-${blockId++}`} lang={match[1].trim()} code={match[2].replace(/\n$/, "")} />
    );
    cursor = match.index + match[0].length;
  }
  if (cursor < text.length) {
    pushTextSegment(text.slice(cursor));
  }

  return <div className="md-body">{blocks}</div>;
}
