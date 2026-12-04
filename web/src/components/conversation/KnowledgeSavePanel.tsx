"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { cancelKnowledgeSave, confirmKnowledgeSave, getKnowledgeSaveIntents } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { bcp47 } from "@/lib/format";
import type { KnowledgeSaveIntent } from "@/lib/types";
import { Button } from "@/components/ui/Button";

interface Props {
  conversationId?: string;
  /** Increment after a turn ends, including an interrupted stream. */
  revision?: number;
}

/** A conversation switch must discard all approval state synchronously, not one
 * effect later. Late reads/writes belong to the unmounted keyed child only. */
export function KnowledgeSavePanel({ conversationId, revision = 0 }: Props) {
  return conversationId
    ? <ConversationKnowledgeSaves key={conversationId} conversationId={conversationId} revision={revision} />
    : null;
}

function safeSourceUrl(value: string): string | null {
  try {
    const url = new URL(value);
    return (url.protocol === "https:" || url.protocol === "http:") && !url.username && !url.password
      ? url.href : null;
  } catch { return null; }
}

function ConversationKnowledgeSaves({ conversationId, revision }: Required<Props>) {
  const { t, locale } = useI18n();
  const [intents, setIntents] = useState<KnowledgeSaveIntent[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [errorKey, setErrorKey] = useState<string | null>(null);
  const mounted = useRef(false);
  const readSequence = useRef(0);
  const actionInFlight = useRef(false);

  const refresh = useCallback(async () => {
    const sequence = ++readSequence.current;
    setLoading(true);
    setErrorKey(null);
    try {
      const result = await getKnowledgeSaveIntents(conversationId);
      if (mounted.current && sequence === readSequence.current) setIntents(result);
    } catch {
      if (mounted.current && sequence === readSequence.current) setErrorKey("knowledgeSave.loadFailed");
    } finally {
      if (mounted.current && sequence === readSequence.current) setLoading(false);
    }
  }, [conversationId]);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => { void refresh(); }, [refresh, revision]);

  async function decide(intent: KnowledgeSaveIntent, action: "confirm" | "cancel") {
    // The ref closes the same-tick double-click gap before React paints disabled.
    if (actionInFlight.current || intent.state !== "pending") return;
    actionInFlight.current = true;
    ++readSequence.current; // A pre-write GET cannot overwrite a later receipt.
    setBusy(intent.intent_id);
    setErrorKey(null);
    try {
      const write = action === "confirm" ? confirmKnowledgeSave : cancelKnowledgeSave;
      const updated = await write(conversationId, intent.intent_id, intent.intent_version);
      if (!mounted.current) return;
      setIntents((current) => current.map((row) => row.intent_id === updated.intent_id ? updated : row));
      // Rehydrate from storage after every explicit decision. No LLM turn is sent.
      await refresh();
    } catch {
      if (mounted.current) setErrorKey("knowledgeSave.actionFailed");
    } finally {
      if (mounted.current) { setBusy(null); setLoading(false); }
      actionInFlight.current = false;
    }
  }

  function dateLabel(value: string | number): string {
    const date = new Date(typeof value === "number" ? value * 1000 : value);
    return Number.isFinite(date.getTime()) ? date.toLocaleString(bcp47(locale)) : t("common.unknown");
  }

  return (
    <section className="mt-6 rounded-lg border border-border-control bg-surface p-4" aria-label={t("knowledgeSave.heading")}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="m-0 text-sm font-semibold">{t("knowledgeSave.heading")}</h3>
        <Button size="sm" disabled={loading || busy !== null} onClick={() => void refresh()}>
          {t("knowledgeSave.refresh")}
        </Button>
      </div>
      {errorKey ? <p role="alert" className="text-sm text-(--status-fail)">{t(errorKey)}</p> : null}
      {loading ? <p role="status" className="text-sm text-text-muted">{t("common.loading")}</p> : null}
      {!loading && !errorKey && intents.length === 0 ? <p className="text-sm text-text-muted">{t("knowledgeSave.empty")}</p> : null}
      {intents.map((intent) => {
        const sourceUrl = safeSourceUrl(intent.url);
        const receipt = intent.state === "confirmed" && intent.receipt?.verification === "persisted"
          && intent.receipt.content_hash === intent.content_hash && intent.receipt.scope === intent.scope
          && intent.receipt.source_id && intent.receipt.chunk_id ? intent.receipt : null;
        const storedStatus = receipt && ["candidate", "approved", "rejected"].includes(receipt.status)
          ? receipt.status : "unknown";
        return (
          <article key={intent.intent_id} className="mt-4 border-t border-border-control pt-4">
            <h4 className="m-0 break-words text-sm font-semibold">{intent.title || intent.url}</h4>
            <p className="my-1 text-sm font-medium" role="status">{t(`knowledgeSave.state.${intent.state}`)}</p>
            <p className="my-1 text-sm">{t(`knowledgeSave.scope.${intent.scope}`, { project: intent.project_id ?? t("common.unknown") })}</p>
            {sourceUrl
              ? <a className="focus-ring break-all text-sm text-accent underline" href={sourceUrl} target="_blank" rel="noopener noreferrer">{intent.url}</a>
              : <p className="break-all text-sm text-text-muted">{intent.url}</p>}
            <p className="my-1 text-xs text-text-muted">
              {t("knowledgeSave.retrieved")}: <time dateTime={intent.retrieved_at}>{dateLabel(intent.retrieved_at)}</time>
            </p>
            <p className="my-1 text-xs text-text-muted">{t("knowledgeSave.source", { source: intent.source_type })} · {t("knowledgeSave.terms", { terms: intent.terms_status })}</p>
            <p className="my-1 break-all text-xs text-text-muted">{t("knowledgeSave.hash")}: <code>{intent.content_hash}</code></p>
            <p className="my-2 text-sm">{t("knowledgeSave.exactText")}</p>
            {intent.truncated ? <p className="text-sm text-(--status-warn)">{t("knowledgeSave.truncated")}</p> : null}
            <details className="my-2">
              <summary className="focus-ring cursor-pointer py-2 text-sm font-medium">{t("knowledgeSave.inspect")}</summary>
              {/* External source text is data, never HTML or Markdown instructions. */}
              <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-md bg-surface-sunken p-3 font-sans text-sm">{intent.text}</pre>
            </details>
            <p className="my-2 text-xs text-text-muted">{t("knowledgeSave.notAuthority")}</p>
            {intent.scope === "global" ? <p className="my-2 text-sm text-text-secondary">{t("knowledgeSave.globalCandidate")}</p> : null}
            {intent.state === "pending" ? <>
              <p className="text-xs text-text-muted">{t("knowledgeSave.expires")}: {dateLabel(intent.expires_at)}</p>
              <div className="flex flex-wrap gap-2">
                <Button size="sm" variant="primary" disabled={busy !== null || loading} onClick={() => void decide(intent, "confirm")}>
                  {busy === intent.intent_id ? t("knowledgeSave.busy") : t("knowledgeSave.confirm")}
                </Button>
                <Button size="sm" disabled={busy !== null || loading} onClick={() => void decide(intent, "cancel")}>{t("knowledgeSave.cancel")}</Button>
              </div>
            </> : null}
            {receipt ? <div className="mt-3 rounded-md border border-border-control p-3">
              <p className="m-0 text-sm font-semibold">{t("knowledgeSave.receipt")}</p>
              <dl className="my-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
                <dt>{t("knowledgeSave.sourceId")}</dt><dd className="m-0 break-all">{receipt.source_id}</dd>
                <dt>{t("knowledgeSave.chunkId")}</dt><dd className="m-0 break-all">{receipt.chunk_id}</dd>
              </dl>
              <p className="my-1 text-sm">{t("knowledgeSave.storedStatus", { status: t(`knowledgeSave.status.${storedStatus}`) })}</p>
              <p className="my-1 text-xs text-text-muted">{t(receipt.created ? "knowledgeSave.created" : "knowledgeSave.existing")}</p>
              {receipt.replayed ? <p className="my-1 text-xs text-text-muted">{t("knowledgeSave.replayed")}</p> : null}
            </div> : intent.state === "confirmed" ? <p role="alert" className="text-sm text-(--status-warn)">{t("knowledgeSave.receiptMissing")}</p> : null}
          </article>
        );
      })}
    </section>
  );
}
