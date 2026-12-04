"use client";

/**
 * Keeps every conversation that is still streaming mounted while the reader
 * opens another one. A single `<Conversation>` used to be keyed by the active
 * id, so changing threads unmounted the fetch reader and left the old answer
 * without a UI (or a completion notification).
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Conversation, type PendingQuestion } from "./Conversation";
import type { RailItem } from "./Rail";
import type { LiveTurnState } from "./LiveTurn";

export interface ConversationSessionSnapshot {
  key: string;
  conversationId?: string;
  fileId?: string;
  fileName?: string;
  projectId?: string;
  initialQuestion?: PendingQuestion;
  title?: string;
}

export interface ConversationCompletion {
  title?: string;
  conversationId?: string;
}

interface Props {
  activeKey: string;
  activeConversationId?: string;
  fileId?: string;
  fileName?: string;
  projectId?: string;
  initialQuestion?: PendingQuestion;
  onCoordinateClick: (coordinate: string) => void;
  onOpenInRail?: (item: RailItem) => void;
  onConversationId?: (key: string, cid: string | null) => void;
  onTurnComplete?: (
    snapshot: ConversationSessionSnapshot,
    completion?: ConversationCompletion,
  ) => void;
  onLiveTurn?: (snapshot: ConversationSessionSnapshot, live: LiveTurnState | null) => void;
  uploader?: React.ReactNode;
}

function snapshotFromProps(props: Props): ConversationSessionSnapshot {
  return {
    key: props.activeKey,
    conversationId: props.activeConversationId,
    fileId: props.fileId,
    fileName: props.fileName,
    projectId: props.projectId,
    initialQuestion: props.initialQuestion,
  };
}

export function ConversationHost({
  activeKey,
  activeConversationId,
  fileId,
  fileName,
  projectId,
  initialQuestion,
  onCoordinateClick,
  onOpenInRail,
  onConversationId,
  onTurnComplete,
  onLiveTurn,
  uploader,
}: Props) {
  const activeSnapshot = useMemo(
    () =>
      snapshotFromProps({
        activeKey,
        activeConversationId,
        fileId,
        fileName,
        projectId,
        initialQuestion,
        onCoordinateClick,
      }),
    [activeKey, activeConversationId, fileId, fileName, projectId, initialQuestion, onCoordinateClick],
  );
  const [sessions, setSessions] = useState<ConversationSessionSnapshot[]>([]);
  const snapshotsRef = useRef(new Map<string, ConversationSessionSnapshot>());

  // Keep the active context authoritative while retaining the previous entries
  // verbatim. The previous entry is the one whose stream may still be running.
  useEffect(() => {
    snapshotsRef.current.set(activeKey, activeSnapshot);
    setSessions((current) => {
      const found = current.some((session) => session.key === activeKey);
      if (!found) return [...current, activeSnapshot];
      return current.map((session) => (session.key === activeKey ? activeSnapshot : session));
    });
  }, [activeKey, activeSnapshot]);

  const entries = useMemo(() => {
    const byKey = new Map(sessions.map((session) => [session.key, session]));
    byKey.set(activeKey, activeSnapshot);
    return [...byKey.values()];
  }, [activeKey, activeSnapshot, sessions]);

  const snapshotFor = useCallback((key: string) => {
    return snapshotsRef.current.get(key) ?? (key === activeKey ? activeSnapshot : { key });
  }, [activeKey, activeSnapshot]);

  const handleConversationId = useCallback(
    (key: string, cid: string | null) => {
      const previous = snapshotFor(key);
      const next = { ...previous, conversationId: cid ?? undefined };
      snapshotsRef.current.set(key, next);
      setSessions((current) =>
        current.map((session) => (session.key === key ? next : session)),
      );
      onConversationId?.(key, cid);
    },
    [onConversationId, snapshotFor],
  );

  const handleLiveTurn = useCallback(
    (key: string, live: LiveTurnState | null) => {
      onLiveTurn?.(snapshotFor(key), live);
    },
    [onLiveTurn, snapshotFor],
  );

  const handleTurnComplete = useCallback(
    (key: string, completion?: ConversationCompletion) => {
      const previous = snapshotFor(key);
      const next = {
        ...previous,
        conversationId: completion?.conversationId ?? previous.conversationId,
        title: completion?.title?.trim() || previous.title,
      };
      snapshotsRef.current.set(key, next);
      setSessions((current) =>
        current.map((session) => (session.key === key ? next : session)),
      );
      onTurnComplete?.(next, completion);
    },
    [onTurnComplete, snapshotFor],
  );

  return (
    <>
      {entries.map((session) => (
        <div key={session.key} className="h-full" hidden={session.key !== activeKey}>
          <Conversation
            fileId={session.fileId}
            initialQuestion={session.initialQuestion}
            onCoordinateClick={onCoordinateClick}
            onOpenInRail={onOpenInRail}
            initialConversationId={session.conversationId}
            onConversationId={(cid) => handleConversationId(session.key, cid)}
            onLiveTurn={(live) => handleLiveTurn(session.key, live)}
            onTurnComplete={(completion) => handleTurnComplete(session.key, completion)}
            uploader={session.key === activeKey ? uploader : undefined}
          />
        </div>
      ))}
    </>
  );
}
