import type { HistoryItem } from "@/api/standards";
import { formatDate } from "@/lib/utils";

export interface EventMeta {
  icon: string;
  label: string;
  badgeClass: string;
}

// badgeClass follows the same <tint fill> + <hairline> + <readable text> shape
// as badgeVariants in components/ui/badge.tsx, drawn from the same six accent
// families so the timeline reads as part of the system. These must stay
// tokenised: the raw values they replaced (text-emerald-400 on a 15% emerald
// tint, text-slate-400, …) were dark-theme-only and measured under 2:1 against
// a white card, which is the contrast failure the theme rework set out to fix.
//
// Eight event types onto six families means some reuse. The hue carries
// severity, and the icon plus label carry the specific event: the two mundane
// "something changed" entries take the neutral treatment, and the four
// lifecycle events keep the hue badge.tsx already uses for that status.
export const EVENT_META: Record<string, EventMeta> = {
  new: {
    icon: "✦",
    label: "Standard Discovered",
    badgeClass: "border-success-line bg-success-soft text-success",
  },
  updated: {
    icon: "↻",
    label: "Details Updated",
    badgeClass: "border-border-strong bg-foreground/5 text-muted-foreground",
  },
  amended: {
    icon: "⊕",
    label: "Amendment Added",
    badgeClass: "border-warning-line bg-warning-soft text-warning",
  },
  withdrawn: {
    icon: "✕",
    label: "Standard Withdrawn",
    badgeClass: "border-danger-line bg-danger-soft text-danger",
  },
  replaced: {
    icon: "→",
    label: "Standard Replaced",
    badgeClass: "border-violet-line bg-violet-soft text-violet",
  },
  purchased: {
    icon: "★",
    label: "Marked as Purchased",
    badgeClass: "border-brand-line bg-brand-soft text-brand",
  },
  status_change: {
    icon: "⟳",
    label: "Status Changed",
    badgeClass: "border-info-line bg-info-soft text-info",
  },
  default: {
    icon: "•",
    label: "Updated",
    badgeClass: "border-border bg-foreground/5 text-muted-foreground",
  },
};

export function getEventMeta(eventType: string): EventMeta {
  return EVENT_META[eventType] ?? EVENT_META.default;
}

export interface SecondaryLine {
  text: string;
  italic?: boolean;
}

export function getSecondaryLine(item: HistoryItem): SecondaryLine | null {
  const oldValue = item.old_value;
  const newValue = item.new_value;

  if (oldValue) {
    if (oldValue.stage !== newValue.stage && newValue.stage != null) {
      return { text: `Stage: ${oldValue.stage ?? "—"} → ${newValue.stage}` };
    }
    if (oldValue.status !== newValue.status && newValue.status != null) {
      return { text: `Status: ${oldValue.status ?? "—"} → ${newValue.status}` };
    }
    if (oldValue.stage_name !== newValue.stage_name && newValue.stage_name != null) {
      return { text: String(newValue.stage_name), italic: true };
    }
  }

  if (typeof newValue.amendment_reference === "string" && newValue.amendment_reference) {
    return { text: newValue.amendment_reference };
  }

  if (oldValue === null && typeof newValue.iso_reference === "string" && newValue.iso_reference) {
    return { text: `ISO Reference: ${newValue.iso_reference}` };
  }

  return null;
}

// ── What a history entry actually means ─────────────────────────────────────
// The stored event type is coarse ("new", "updated"). The timeline reads
// better when it says what really happened: a record created by hand, the
// first time ISO filled in its details, a stage moving, and so on.

export interface EventDescription extends EventMeta {
  detail: SecondaryLine | null;
  /** Where the standard stood at this point, in ISO stage terms. */
  stage?: string;
}

const MILESTONE_STAGE: Record<string, string> = {
  edition_published: "Stage 60.60 · Published",
  confirmed: "Stage 90.93 · Confirmed",
  under_revision: "Stage 90.92 · Under revision",
  withdrawn: "Stage 95.99 · Withdrawn",
  replaced: "Superseded by a newer edition",
  amended: "Amendment published",
  corrected: "Corrigendum published",
};

const STORY_WORDS: Record<string, string> = {
  edition_published: "Published",
  confirmed: "Confirmed",
  under_revision: "Revision started",
  withdrawn: "Withdrawn",
  replaced: "Replaced",
  amended: "Amended",
  corrected: "Corrected",
};

/** One short step of the standard's life story, or null for entries that are not milestones. */
export function storyStep(item: HistoryItem): string | null {
  const v = (item.new_value ?? {}) as Record<string, unknown>;
  const when = displayDate(item);
  if (isResearched(item)) {
    const word = STORY_WORDS[String(v.milestone)];
    return word ? `${word} ${when}` : null;
  }
  if (item.event_type === "purchased") return `Purchased ${when}`;
  if (item.event_type === "withdrawn") return `Withdrawn ${when}`;
  if (item.event_type === "replaced") return `Replaced ${when}`;
  if (item.event_type === "updated" && item.old_value) {
    const a = str((item.old_value as Record<string, unknown>).stage);
    const b = str(v.stage);
    if (a && b && a !== b) return `Stage ${a} → ${b}`;
  }
  return null;
}

const NEUTRAL_BADGE = "border-border-strong bg-foreground/5 text-muted-foreground";
const SUCCESS_BADGE = "border-success-line bg-success-soft text-success";
const INFO_BADGE = "border-info-line bg-info-soft text-info";

const str = (v: unknown): string | null => (v == null || v === "" ? null : String(v));
const short = (v: string, n = 32) => (v.length > n ? `${v.slice(0, n - 1)}…` : v);

const CHANGED_FIELD_LABELS: [key: string, label: string][] = [
  ["title", "Title"],
  ["status", "Status"],
  ["edition", "Edition"],
  ["tc_committee", "Committee"],
  ["published_date", "Stage date"],
];

// ── Entries researched from public sources ──────────────────────────────────
// These carry the real date of an event (a publication, an amendment, a
// withdrawal) that happened long before the app saw the standard. They are
// marked by a milestone in new_value and a "system" source.

export function isResearched(item: HistoryItem): boolean {
  const v = item.new_value as Record<string, unknown> | null;
  return !!v && typeof v.milestone === "string" && item.source === "system";
}

/** When the app fetched the entry: its created_at, or for researched entries the load time (older loads didn't record it). */
export function fetchedAt(item: HistoryItem): string | null {
  if (!isResearched(item)) return item.created_at;
  return str((item.new_value as Record<string, unknown>).fetched_at);
}

/** The date to show: precise entries use the day, others only what is actually known. */
export function displayDate(item: HistoryItem): string {
  if (!isResearched(item)) return formatDate(item.created_at);
  const v = item.new_value as Record<string, unknown>;
  const iso = str(v.date);
  if (!iso) return formatDate(item.created_at);
  const d = new Date(`${iso}T12:00:00Z`);
  if (v.date_precision === "year") return String(d.getUTCFullYear());
  if (v.date_precision === "month") {
    return d.toLocaleDateString("en-GB", { month: "short", year: "numeric", timeZone: "UTC" });
  }
  return d.toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric", timeZone: "UTC" });
}

export function describeEvent(item: HistoryItem): EventDescription {
  if (isResearched(item)) {
    const v = item.new_value as Record<string, unknown>;
    const base = getEventMeta(item.event_type);
    const badgeClass = v.milestone === "edition_published" ? SUCCESS_BADGE
      : v.milestone === "confirmed" || v.milestone === "under_revision" ? NEUTRAL_BADGE
      : base.badgeClass;
    const detail = str(v.detail);
    return {
      ...base,
      label: str(v.label) ?? base.label,
      badgeClass,
      detail: detail ? { text: detail } : null,
      stage: MILESTONE_STAGE[String(v.milestone)],
    };
  }
  const oldV = item.old_value && typeof item.old_value === "object" ? item.old_value : null;
  const newV = item.new_value ?? {};
  const base = getEventMeta(item.event_type);

  if (item.event_type === "new") {
    const meta = { ...base, label: "Added to Library", badgeClass: SUCCESS_BADGE };
    const notes = item.notes ?? "";
    if (item.source === "system" || notes.startsWith("Added before history")) {
      return {
        ...meta,
        detail: {
          text: notes.startsWith("Values as of")
            ? notes
            : "Added before history was tracked",
          italic: true,
        },
      };
    }
    if (item.source === "rss") {
      if (newV.status === "withdrawn") {
        const since = str(newV.published_date);
        return {
          ...meta,
          detail: { text: `already withdrawn${since ? ` (since ${formatDate(since)})` : ""}` },
        };
      }
      const stage = str(newV.stage);
      return { ...meta, detail: stage ? { text: `Stage ${stage}` } : null };
    }
    return { ...meta, detail: null };
  }

  if (item.event_type === "purchased") {
    return { ...base, label: "Marked as Purchased", detail: null };
  }

  if (item.event_type === "status_change" && newV.is_purchased === false) {
    return { ...base, label: "Purchase Removed", badgeClass: NEUTRAL_BADGE, detail: null };
  }

  if (item.event_type === "updated" && oldV) {
    const oldStage = str(oldV.stage);
    const newStage = str(newV.stage);

    if (oldStage == null && newStage != null) {
      const published = str(newV.published_date);
      return {
        ...base,
        label: "Details Synced from ISO",
        badgeClass: NEUTRAL_BADGE,
        detail: {
          text: `Stage ${newStage}${published ? ` · stage date ${formatDate(published)}` : ""}`,
        },
      };
    }

    if (oldStage != null && newStage != null && oldStage !== newStage) {
      const effective = str(newV.published_date);
      return {
        ...base,
        label: "Stage Changed",
        badgeClass: INFO_BADGE,
        detail: {
          text: `${oldStage} → ${newStage}${effective ? ` · stage date ${formatDate(effective)}` : ""}`,
        },
      };
    }

    const changed = CHANGED_FIELD_LABELS.filter(([key]) => str(oldV[key]) !== str(newV[key]));
    if (changed.length > 0) {
      const [key, label] = changed[0];
      const fmt = (v: unknown) => {
        const t = str(v);
        if (t == null) return "—";
        return key === "published_date" ? formatDate(t) : short(t);
      };
      const more = changed.length > 1 ? ` (+${changed.length - 1} more)` : "";
      return {
        ...base,
        label: "Details Changed",
        badgeClass: NEUTRAL_BADGE,
        detail: { text: `${label}: ${fmt(oldV[key])} → ${fmt(newV[key])}${more}` },
      };
    }
  }

  return { ...base, detail: getSecondaryLine(item) };
}

export function diffFields(
  oldValue: Record<string, unknown> | null,
  newValue: Record<string, unknown>
): Set<string> {
  const changed = new Set<string>();
  if (!oldValue) return changed;

  for (const key of new Set([...Object.keys(oldValue), ...Object.keys(newValue)])) {
    if (oldValue[key] !== newValue[key]) {
      changed.add(key);
    }
  }
  return changed;
}

export const AMENDMENT_FIELDS = [
  "amendment_reference",
  "amendment_stage",
  "amendment_stage_name",
  "amendment_status",
] as const;

export function hasAmendmentFields(value: Record<string, unknown>): boolean {
  return AMENDMENT_FIELDS.some((key) => value[key] != null);
}
