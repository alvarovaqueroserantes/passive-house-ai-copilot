/**
 * The rail's permanent edge.
 *
 * Two problems, and only one of them is about looks.
 *
 * THE REAL DEFECT: closing the rail DESTROYED what was in it. `setRail(null)`
 * is the only close path, so a reader who opened a KPI breakdown, closed the
 * panel to see the answer underneath, and wanted it back had to find the tool
 * card in the conversation and click it again — assuming the turn was still on
 * screen. The same for a cell: re-find the citation chip. An artefact you have
 * to re-open by re-finding its source is an artefact you did not really keep.
 *
 * THE PERCEPTION: a lane that only exists while something is in it reads as
 * transient — "just a hover thing", in the owner's words — however much space
 * it reserves. Reserved space alone does not fix that, because the reader never
 * sees the space reserved.
 *
 * The strip holds what the rail has been shown, so a closed panel can be
 * reopened without re-finding its source.
 *
 * IT SHOWS NOTHING UNTIL IT HOLDS SOMETHING, and that is a correction.
 * The first version rendered both slots always, DISABLED and named, on the
 * argument that a disabled-but-labelled button says "this lane exists and this
 * is what it will hold". The owner read it as broken: *"why is there a bar on
 * the right with icons that cannot be clicked?"*. They are right and the
 * argument was a rationalisation — a control whose only state a new reader ever
 * sees is "cannot be pressed" teaches them the interface is broken, and no
 * tooltip they have not hovered can undo that first impression.
 *
 * So an empty strip is an empty strip: 48px of quiet edge, no buttons. A slot
 * appears when there is something in it, which is also the first moment its
 * label means anything.
 *
 * It also gives the smoke suite a stable role/name handle for opening the rail,
 * which the old design did not have: the only way in was to find a citation
 * chip first.
 *
 * BELOW 901px THE STRIP DOES NOT EXIST. A phone has no 48px to spare on chrome,
 * and the rail there is a full-screen drawer that a reader closes rather than
 * parks. `.platform-rail-strip` is display:none under the breakpoint.
 */
"use client";
import { FileSpreadsheet, Wrench } from "lucide-react";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";

/** Which artefact the rail is showing, or `null` when it is collapsed. */
export type RailSlot = "cell" | "tool";

export interface RailStripProps {
  /** The coordinate currently parked in the cell slot, if any. */
  cellLabel?: string;
  /** The title currently parked in the tool slot, if any. */
  toolLabel?: string;
  active: RailSlot | null;
  /** Open a slot, or collapse the rail when the active one is clicked again. */
  onToggle: (slot: RailSlot) => void;
  /**
   * Called with each slot's button as it mounts and `null` as it unmounts.
   *
   * WCAG 2.4.3. Closing the rail with its X removed the focused element from
   * the document, and the browser's answer to that is `document.body` — so a
   * keyboard reader who closed the panel landed nowhere and had to tab from the
   * top of the page to get back to what they had just been reading. The strip
   * button is where they came FROM and where the artefact still is.
   *
   * A callback ref rather than a `RefObject` map, because the buttons are
   * conditionally rendered — a slot with nothing parked in it is not in the DOM
   * at all — and a stale entry that focuses a removed node is silently the same
   * bug in a different place.
   */
  slotRef?: (slot: RailSlot, el: HTMLButtonElement | null) => void;
}

export function RailStrip({ cellLabel, toolLabel, active, onToggle, slotRef }: RailStripProps) {
  const { t } = useI18n();

  const slots: {
    slot: RailSlot;
    label: string | undefined;
    icon: React.ReactNode;
  }[] = [
    {
      slot: "cell",
      label: cellLabel,
      icon: <FileSpreadsheet size={16} strokeWidth={1.5} aria-hidden />,
    },
    {
      slot: "tool",
      label: toolLabel,
      icon: <Wrench size={16} strokeWidth={1.5} aria-hidden />,
    },
  ];

  return (
    <div
      className="platform-rail-strip flex flex-col items-center gap-1 border-l border-border bg-surface py-2"
      // A toolbar rather than a navigation: these do not go anywhere, they
      // change what the neighbouring region shows.
      role="toolbar"
      aria-orientation="vertical"
      aria-label={t("rail.stripAria")}
    >
      {slots.map(({ slot, label, icon }) => {
        // Nothing parked, nothing rendered. See the header.
        if (!label) return null;
        const isActive = active === slot;
        return (
          <button
            key={slot}
            ref={(el) => slotRef?.(slot, el)}
            type="button"
            onClick={() => onToggle(slot)}
            aria-pressed={isActive}
            aria-label={t(`rail.slot.${slot}`, { name: label })}
            title={label}
            className={cn(
              // 44px, the platform's own floor, in a 48px strip.
              "grid size-11 shrink-0 place-items-center rounded-md focus-ring",
              "transition-colors duration-(--motion-fast) ease-(--ease-out)",
              isActive
                ? "bg-accent-subtle text-accent"
                : "text-text-muted hover:bg-surface-sunken hover:text-foreground",
              // Never colour alone (WCAG 1.4.1): the active slot also carries a
              // border, and `aria-pressed` carries it for assistive tech.
              isActive && "border border-accent-border",
            )}
          >
            {icon}
          </button>
        );
      })}
    </div>
  );
}
