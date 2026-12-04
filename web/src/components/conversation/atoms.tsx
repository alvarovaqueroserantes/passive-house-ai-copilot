/**
 * The three shared micro-pieces of the conversation surface: the spinner, the
 * elapsed-seconds counter that proves a silent turn is still alive, and the
 * style object every inline coordinate button wears.
 *
 * Moved verbatim out of components/Conversation.tsx (R3/W2).
 */
"use client";
import { useEffect, useState } from "react";
import { useI18n } from "@/lib/i18n";

// ── Micro components ──────────────────────────────────────────────────────────

export function SmallSpinner() {
  const { t } = useI18n();
  return (
    <span
      role="status"
      aria-label={t("a11y.loading")}
      style={{
        display: "inline-block",
        width: "10px",
        height: "10px",
        border: "1.5px solid var(--col-border)",
        borderTopColor: "var(--col-accent)",
        borderRadius: "50%",
        animation: "spin 0.8s linear infinite",
        flexShrink: 0,
      }}
    />
  );
}

/** Ticks once per second while mounted — proves the turn is still alive
 *  during the silent window before the first text event arrives. */
export function ElapsedSeconds({ startedAt }: { startedAt: number }) {
  const [elapsed, setElapsed] = useState(() =>
    Math.max(0, Math.round((Date.now() - startedAt) / 1000)),
  );
  useEffect(() => {
    const id = setInterval(
      () => setElapsed(Math.max(0, Math.round((Date.now() - startedAt) / 1000))),
      1000,
    );
    return () => clearInterval(id);
  }, [startedAt]);
  return <>{elapsed}s</>;
}

export const COORD_BTN: React.CSSProperties = {
  background: "none",
  border: "none",
  padding: "0 4px",
  cursor: "pointer",
  fontFamily: "var(--font-mono)",
  fontSize: "0.72rem",
  color: "var(--col-accent)",
  textDecoration: "underline dotted",
};
