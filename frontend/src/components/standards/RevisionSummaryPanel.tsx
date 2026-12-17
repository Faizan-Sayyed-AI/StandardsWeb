import { ArrowRight } from "lucide-react";
import type { RevisionChange, RevisionSummary } from "@/api/standards";

const CHANGE_STYLE: Record<RevisionChange["change"], { label: string; className: string }> = {
  new: { label: "New", className: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300" },
  revised: { label: "Revised", className: "bg-amber-500/15 text-amber-700 dark:text-amber-300" },
  removed: { label: "Removed", className: "bg-red-500/15 text-red-700 dark:text-red-300" },
  clarified: { label: "Clarified", className: "bg-foreground/10 text-muted-foreground" },
};

const KIND_LABEL: Record<RevisionSummary["kind"], string> = {
  edition: "Edition",
  amendment: "Amendment",
  corrigendum: "Corrigendum",
};

function group(changes: RevisionChange[]) {
  const isAnnex = (c: RevisionChange) => /^annex|^appendi/i.test(c.location);
  const isClause = (c: RevisionChange) => /^(clause|section|table|figure)/i.test(c.location);
  return [
    { title: "Clauses", items: changes.filter(isClause) },
    { title: "Annexes", items: changes.filter(isAnnex) },
    { title: "Other", items: changes.filter(c => !isClause(c) && !isAnnex(c)) },
  ].filter(g => g.items.length > 0);
}

export function RevisionSummaryPanel({
  reference,
  summary,
}: {
  reference: string;
  summary: RevisionSummary;
}) {
  const groups = group(summary.changes);
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="rounded-full bg-foreground/10 px-2.5 py-0.5 text-xs font-medium">
          {KIND_LABEL[summary.kind]}
        </span>
        <span className="text-muted-foreground">{summary.compared_to_reference}</span>
        <ArrowRight className="h-4 w-4 text-muted-foreground" />
        <span className="font-medium">{reference}</span>
      </div>

      <div>
        <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">In short</p>
        <p className="mt-1 text-sm leading-relaxed">{summary.summary}</p>
      </div>

      {groups.map(g => (
        <div key={g.title}>
          <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{g.title}</p>
          <ul className="mt-2 divide-y rounded-lg border">
            {g.items.map((c, i) => {
              const style = CHANGE_STYLE[c.change];
              return (
                <li key={`${c.location}-${i}`} className="flex gap-3 p-3 text-sm">
                  <span className="w-24 shrink-0 font-medium">{c.location}</span>
                  <div className="min-w-0 flex-1">
                    <p className="font-medium">{c.topic}</p>
                    {c.detail && <p className="mt-0.5 text-muted-foreground">{c.detail}</p>}
                  </div>
                  <span className={`h-fit shrink-0 rounded-full px-2 py-0.5 text-xs font-medium ${style.className}`}>
                    {style.label}
                  </span>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </div>
  );
}
