import { useState } from "react";
import { Link } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, BellRing, CheckCheck, CheckCircle2, ShieldAlert } from "lucide-react";
import {
  acknowledgeAlert,
  acknowledgeAllAlerts,
  getAlertSummary,
  listAlerts,
  type Alert,
  type AlertState,
} from "@/api/alerts";
import { QueryError } from "@/components/QueryError";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { cn, timeAgo } from "@/lib/utils";

const EVENT_LABEL: Record<string, string> = {
  withdrawn: "Withdrawn",
  replaced: "Replaced",
  updated: "Details changed",
  amended: "Amended",
  status_change: "Stage changed",
};

function AlertCard({ alert, onAcknowledge, busy }: { alert: Alert; onAcknowledge: () => void; busy: boolean }) {
  const critical = alert.severity === "critical";
  return (
    <div
      className={cn(
        "flex gap-4 rounded-xl border border-l-4 p-4",
        alert.is_acknowledged
          ? "border-border border-l-border bg-card opacity-70"
          : critical
            ? "border-danger-line border-l-danger bg-danger-soft"
            : "border-warning-line border-l-warning bg-warning-soft"
      )}
    >
      <div className={cn("mt-0.5 shrink-0", critical ? "text-danger" : "text-warning")}>
        {critical ? <ShieldAlert className="h-5 w-5" /> : <AlertTriangle className="h-5 w-5" />}
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={cn(
              "rounded px-1.5 py-0.5 text-[11px] font-semibold uppercase tracking-wide",
              critical ? "bg-danger text-white" : "bg-warning text-white"
            )}
          >
            {alert.label || (EVENT_LABEL[alert.event_type] ?? alert.event_type)}
          </span>
          {alert.standard_id ? (
            <Link to={`/standards/${alert.standard_id}`} className="font-semibold text-foreground hover:underline">
              {alert.standard_reference ?? alert.title}
            </Link>
          ) : (
            <span className="font-semibold">{alert.title}</span>
          )}
          <span className="text-xs text-muted-foreground">{timeAgo(alert.created_at)}</span>
        </div>
        {alert.standard_title && <p className="mt-1 text-sm text-foreground">{alert.standard_title}</p>}
        <p className="mt-1 text-sm text-muted-foreground">{alert.body}</p>
      </div>
      <div className="flex shrink-0 flex-col items-end gap-2">
        {alert.standard_id && (
          <Button asChild size="sm" variant="outline">
            <Link to={`/standards/${alert.standard_id}`}>View standard</Link>
          </Button>
        )}
        {!alert.is_acknowledged && (
          <Button size="sm" variant="ghost" onClick={onAcknowledge} disabled={busy} className="gap-1">
            <CheckCircle2 className="h-3.5 w-3.5" />
            Acknowledge
          </Button>
        )}
      </div>
    </div>
  );
}

function Section({ title, hint, alerts, onAck, busy }: {
  title: string;
  hint: string;
  alerts: Alert[];
  onAck: (id: string) => void;
  busy: boolean;
}) {
  if (alerts.length === 0) return null;
  return (
    <section className="space-y-3">
      <div>
        <h2 className="text-sm font-semibold uppercase tracking-wide text-muted-foreground">
          {title} <span className="tabular">({alerts.length})</span>
        </h2>
        <p className="text-xs text-muted-foreground">{hint}</p>
      </div>
      <div className="space-y-3">
        {alerts.map(a => (
          <AlertCard key={a.id} alert={a} busy={busy} onAcknowledge={() => onAck(a.id)} />
        ))}
      </div>
    </section>
  );
}

const PAGE_SIZE = 5;

export function AlertsPage() {
  const [state, setState] = useState<AlertState>("open");
  const [page, setPage] = useState(1);
  const qc = useQueryClient();

  const summary = useQuery({ queryKey: ["alerts", "summary"], queryFn: getAlertSummary, refetchInterval: 30_000 });
  const list = useQuery({
    queryKey: ["alerts", "list", state, page],
    queryFn: () => listAlerts(state, page, PAGE_SIZE),
    placeholderData: keepPreviousData,
  });

  const refresh = () => qc.invalidateQueries({ queryKey: ["alerts"] });
  const ackOne = useMutation({ mutationFn: acknowledgeAlert, onSuccess: refresh });
  const ackAll = useMutation({
    mutationFn: acknowledgeAllAlerts,
    onSuccess: () => {
      setPage(1);
      refresh();
    },
  });

  const items = list.data?.items ?? [];
  const critical = items.filter(a => a.severity === "critical");
  const important = items.filter(a => a.severity !== "critical");
  const s = summary.data;
  const total = list.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  // Acknowledging the only alert on the last page would leave an empty page, so step back first.
  const acknowledgeOne = (id: string) =>
    ackOne.mutate(id, {
      onSuccess: () => {
        if (items.length === 1 && page > 1) setPage(page - 1);
      },
    });

  const switchTab = (tab: AlertState) => {
    setState(tab);
    setPage(1);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-bold">
            <BellRing className="h-6 w-6" /> Alerts
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Something happened to a standard you have purchased. Withdrawals and replacements come first.
          </p>
        </div>
        {state === "open" && (s?.open ?? 0) > 0 && (
          <Button variant="outline" size="sm" onClick={() => ackAll.mutate()} disabled={ackAll.isPending} className="gap-1">
            <CheckCheck className="h-4 w-4" /> Acknowledge all
          </Button>
        )}
      </div>

      <div className="grid gap-3 sm:grid-cols-3">
        <div className="rounded-xl border border-danger-line bg-danger-soft p-4">
          <p className="text-xs font-semibold uppercase tracking-wide text-danger">Critical</p>
          <p className="tabular mt-1 text-3xl font-bold text-danger">{s?.critical_open ?? "—"}</p>
          <p className="text-xs text-muted-foreground">withdrawn or replaced, not yet acknowledged</p>
        </div>
        <div className="rounded-xl border border-warning-line bg-warning-soft p-4">
          <p className="text-xs font-semibold uppercase tracking-wide text-warning">Important</p>
          <p className="tabular mt-1 text-3xl font-bold text-warning">{s?.important_open ?? "—"}</p>
          <p className="text-xs text-muted-foreground">revised, amended or status changed</p>
        </div>
        <div className="rounded-xl border border-border bg-card p-4">
          <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Acknowledged</p>
          <p className="tabular mt-1 text-3xl font-bold">{s?.acknowledged ?? "—"}</p>
          <p className="text-xs text-muted-foreground">already dealt with</p>
        </div>
      </div>

      <div className="inline-flex rounded-lg border bg-muted p-1" role="tablist" aria-label="Alert state">
        {(["open", "acknowledged"] as const).map(tab => (
          <button
            key={tab}
            role="tab"
            aria-selected={state === tab}
            onClick={() => switchTab(tab)}
            className={cn(
              "rounded-md px-4 py-1.5 text-sm font-medium capitalize",
              state === tab ? "bg-card shadow-sm" : "text-muted-foreground hover:text-foreground"
            )}
          >
            {tab}
          </button>
        ))}
      </div>

      {list.isError && <QueryError subject="alerts" onRetry={() => list.refetch()} />}
      {list.isLoading && (
        <div className="space-y-3">
          <Skeleton className="h-24 w-full" />
          <Skeleton className="h-24 w-full" />
        </div>
      )}

      {!list.isLoading && !list.isError && items.length === 0 && (
        <div className="rounded-xl border border-dashed p-10 text-center">
          <CheckCircle2 className="mx-auto mb-2 h-8 w-8 text-success" />
          <p className="font-medium">{state === "open" ? "No open alerts" : "Nothing acknowledged yet"}</p>
          <p className="mt-1 text-sm text-muted-foreground">
            {state === "open"
              ? "None of your purchased standards has changed that needs attention."
              : "Acknowledged alerts will be listed here."}
          </p>
        </div>
      )}

      <Section
        title="Critical"
        hint="You hold a standard that is no longer valid. Decide what to do."
        alerts={critical}
        onAck={acknowledgeOne}
        busy={ackOne.isPending}
      />
      <Section
        title="Important"
        hint="A standard you hold has changed. Check what changed."
        alerts={important}
        onAck={acknowledgeOne}
        busy={ackOne.isPending}
      />
      {total > PAGE_SIZE && (
        <div className="flex items-center justify-between border-t border-border pt-4">
          <p className="text-xs text-muted-foreground">
            Page {page} of {totalPages} · {total} {state === "acknowledged" ? "acknowledged" : "open"} alerts
          </p>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage(p => p - 1)}>
              Previous
            </Button>
            <Button variant="outline" size="sm" disabled={page >= totalPages} onClick={() => setPage(p => p + 1)}>
              Next
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
