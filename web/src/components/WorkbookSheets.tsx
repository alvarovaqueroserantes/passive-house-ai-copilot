/**
 * What the server saw in the workbook, shown to the person who uploaded it.
 *
 * `UploadResult.preview` has carried `{ type: "spreadsheet", sheets: string[],
 * first_rows: string[][] }` since the upload route was written —
 * `file_processing._preview_xlsx` opens the bytes with openpyxl and returns up
 * to 20 sheet names — and NOTHING IN `web/src` HAS EVER RENDERED IT. Grepped:
 * `preview` reaches `page.tsx` and is passed on; `preview_text` is referenced
 * nowhere at all.
 *
 * That is the same read/write asymmetry this repository has now found five
 * times: the server computes something useful, puts it on the wire, and the
 * client drops it on the floor.
 *
 * WHY THE SHEET NAMES ARE WORTH SHOWING, specifically. A PHPP workbook has
 * dozens of tabs with names a reader half-remembers — `Verification`,
 * `Heating`, `Windows`, `Areas`. Naming one in a question is the cheapest way
 * to point the agent at the right part of the book, and a reader cannot name
 * what they have not been shown. It also answers, in one glance and before the
 * ~90s graph compile has finished, the only question that matters right after
 * an upload: DID IT READ MY FILE.
 *
 * It says nothing about the graph, the KPIs or whether anything is usable yet.
 * Those come from the compile, and this is deliberately only a receipt for the
 * read.
 */
"use client";
import { useState } from "react";
import { ChevronRight } from "lucide-react";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";

/** The sheet names in an `UploadResult.preview`, or `[]`.
 *
 *  Exported and total: the shape is the server's, a `.xls` returns a `warning`
 *  branch with no `sheets` at all, and `JSON.parse` output is `unknown` until
 *  something checks it. A caller must not have to guess which of those it got. */
export function sheetNames(preview: unknown): string[] {
  if (!preview || typeof preview !== "object") return [];
  const raw = (preview as Record<string, unknown>).sheets;
  if (!Array.isArray(raw)) return [];
  return raw.filter((s): s is string => typeof s === "string" && s.trim() !== "");
}

/** How many sheets the workbook ACTUALLY has.
 *
 *  Not `sheets.length`. `_preview_xlsx` caps the list at 20 and the server now
 *  sends the real total beside it. Measured on the reference workbook: 42
 *  sheets, 20 sent — and this component printed "20 sheets read", which is a
 *  false statement about somebody's file, made by a platform whose first rule
 *  is that numbers come from tools.
 *
 *  Falls back to the list's length when the server is older than this build and
 *  sends no total. That is the honest floor: it is at least this many. */
/** The preview to render for `fileId` — null when what we hold describes another
 *  workbook.
 *
 *  A function rather than a `===` buried in JSX because it is the invariant this
 *  panel exists under: a sheet count and a list of tab names may only ever be
 *  shown beside the filename they came from. It was broken exactly once, by
 *  state that tracked the last UPLOAD instead of the attached file, and the
 *  reader saw workbook A's tabs under workbook B's name with the words "name any
 *  of these in a question" beneath them. Enforced here, it cannot come back by
 *  someone adding a seventh way to attach a workbook. */
export function previewForFile(
  held: { fileId: string; data: unknown } | null | undefined,
  fileId: string | null | undefined,
): unknown {
  if (!held || !fileId) return null;
  return held.fileId === fileId ? held.data : null;
}

export function sheetTotal(preview: unknown, sample: string[]): number {
  if (preview && typeof preview === "object") {
    const n = (preview as Record<string, unknown>).sheet_count;
    if (typeof n === "number" && Number.isFinite(n) && n >= sample.length) {
      return Math.round(n);
    }
  }
  return sample.length;
}

export function WorkbookSheets({ preview }: { preview: unknown }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const sheets = sheetNames(preview);
  const total = sheetTotal(preview, sheets);
  const truncated = total > sheets.length;

  // Nothing to show is not the same as a failure, and neither is worth a
  // permanent empty box in the sidebar. A `.xls`, or an openpyxl failure, is
  // the `warning` branch: the file uploaded fine and its tabs were unreadable,
  // which is worth one honest line rather than silence or an error.
  if (sheets.length === 0) {
    const failed =
      !!preview && typeof preview === "object" && "warning" in (preview as object);
    if (!failed) return null;
    return (
      <p className="m-0 mt-2 text-2xs leading-relaxed text-text-muted">
        {t("upload.sheetsUnreadable")}
      </p>
    );
  }

  return (
    <div className="mt-2">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className={cn(
          "flex w-full min-h-8 items-center gap-1 rounded px-1 text-left",
          "border-0 bg-transparent text-2xs text-text-muted",
          "cursor-pointer hover:bg-surface-sunken hover:text-foreground focus-ring",
        )}
      >
        <ChevronRight
          size={12}
          strokeWidth={2}
          aria-hidden
          className={cn(
            "shrink-0 transition-transform duration-(--motion-fast) ease-(--ease-out)",
            open && "rotate-90",
          )}
        />
        {total === 1 ? t("upload.sheetsOne") : t("upload.sheetsTitle", { n: total })}
      </button>

      {open && (
        <>
          <ul role="list" className="m-0 mt-1 flex list-none flex-wrap gap-1 p-0">
            {sheets.map((name) => (
              <li
                key={name}
                // Monospace, like every other identifier this product prints:
                // these are names to be TYPED back into a question, not prose.
                className="mono rounded border border-border-subtle bg-surface-sunken px-1.5 py-0.5 text-2xs text-text-secondary"
              >
                {name}
              </li>
            ))}
          </ul>
          {/* SAY THAT THE LIST IS A SAMPLE. The count above is the workbook's
              real total; the names below are the first 20 the server sends. A
              reader who counts the chips and gets a different number would be
              right to distrust both. */}
          {truncated && (
            <p className="m-0 mt-1.5 px-1 text-2xs leading-relaxed text-text-muted">
              {t("upload.sheetsSample", { shown: sheets.length, total })}
            </p>
          )}
          <p className="m-0 mt-1.5 px-1 text-2xs leading-relaxed text-text-muted">
            {t("upload.sheetsHelp")}
          </p>
        </>
      )}
    </div>
  );
}
