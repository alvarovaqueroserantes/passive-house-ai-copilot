/** Citation boundaries in the server's canonical material text. Source labels,
 * quotes and analysis are Markdown-escaped before publication. Inspect escapes
 * BEFORE Markdown consumes them; rendered text nodes cannot retain that intent. */
export function materialSegments(text: string): { text: string; citation: boolean }[] {
  const segments: { text: string; citation: boolean }[] = [];
  let start = 0;
  for (let i = 0; i < text.length; i += 1) {
    if (text[i] === "\\") { i += 1; continue; }
    if (text[i] !== "[") continue;
    const match = text.slice(i, i + 18).match(/^\[[a-z][0-9a-f]{8,15}\]/);
    if (!match) continue;
    if (i > start) segments.push({ text: text.slice(start, i), citation: false });
    segments.push({ text: match[0], citation: true });
    i += match[0].length - 1;
    start = i + 1;
  }
  if (start < text.length) segments.push({ text: text.slice(start), citation: false });
  return segments;
}

/** Decode only the escaping the Python publisher applies, once. The result is
 * still untrusted text: React/HTML escaping must be applied by the caller. */
export function materialLiteral(text: string): string {
  const entities: Record<string, string> = { amp: "&", lt: "<", gt: ">", quot: '"', "#x27": "'" };
  return text.replace(/\\([\\`*_{}\[\]#+!|>])/g, "$1")
    .replace(/&(amp|lt|gt|quot|#x27);/g, (_match, name: string) => entities[name]);
}

/** Replace genuine citation tokens with reserved plain-text markers through the
 * Markdown pass. Markers are chosen outside both raw and decoded source text, so
 * source-controlled labels cannot mint another citation. Other Markdown stays
 * intact (lists, paragraphs, emphasis); no active bracket is inferred afterward. */
export function prepareMaterialMarkdown(text: string) {
  const literal = materialLiteral(text);
  const used = new Set(Array.from((text + literal).matchAll(/PlatformMATERIALCITATION(\d+)X/g), (m) => m[1]));
  let nonce = 0;
  while (used.has(String(nonce))) nonce += 1;
  const prefix = `PlatformMATERIALCITATION${nonce}X`;
  const citations: string[] = [];
  const markdown = materialSegments(text).map((segment) => {
    if (!segment.citation) return segment.text;
    const index = citations.push(segment.text) - 1;
    return `${prefix}${index}END`;
  }).join("");
  return { markdown, citations, marker: new RegExp(`${prefix}(\\d+)END`, "g") };
}
