import { BellRing } from "lucide-react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { getAlertSummary } from "@/api/alerts";
import { useAuth } from "@/contexts/useAuth";
import { cn } from "@/lib/utils";

/** Header shortcut to the Alerts page. Red when a critical alert is open, amber otherwise. */
export function AlertBell() {
  const { user } = useAuth();
  const { data } = useQuery({
    queryKey: ["alerts", "summary"],
    queryFn: getAlertSummary,
    refetchInterval: 30_000,
    enabled: !!user,
  });
  const open = data?.open ?? 0;
  const critical = (data?.critical_open ?? 0) > 0;

  return (
    <Link
      to="/alerts"
      aria-label={
        open
          ? `Alerts, ${open} open${critical ? `, ${data?.critical_open} critical` : ""}`
          : "Alerts"
      }
      className={cn(
        "relative flex h-9 w-9 items-center justify-center rounded-lg border transition-colors",
        critical
          ? "border-danger-line bg-danger-soft text-danger"
          : open
            ? "border-warning-line bg-warning-soft text-warning"
            : "border-border bg-foreground/5 text-muted-foreground hover:bg-muted hover:text-foreground"
      )}
    >
      <BellRing className="h-4 w-4" />
      {open > 0 && (
        <span
          className={cn(
            "absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full px-1 text-[9px] font-bold text-white",
            critical ? "bg-danger" : "bg-warning"
          )}
        >
          {open > 9 ? "9+" : open}
        </span>
      )}
    </Link>
  );
}
