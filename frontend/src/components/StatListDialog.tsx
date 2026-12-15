import { Link } from "react-router-dom";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";

export interface StatListRow {
  key: string;
  to?: string;
  primary: string;
  secondary?: string;
  meta?: string;
}

/**
 * Modal behind a dashboard stat card: the first rows of whatever the number
 * counts, plus a link to the full list when there are more than are shown.
 */
export function StatListDialog({
  open,
  onOpenChange,
  title,
  description,
  rows,
  total,
  isLoading,
  isError,
  viewAll,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description?: string;
  rows: StatListRow[] | undefined;
  total?: number;
  isLoading: boolean;
  isError: boolean;
  viewAll?: { to: string; label: string };
}) {
  const hidden = total !== undefined && rows ? total - rows.length : 0;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          {description && <DialogDescription>{description}</DialogDescription>}
        </DialogHeader>

        {isError ? (
          <p role="alert" className="text-sm">This list could not be loaded.</p>
        ) : isLoading || !rows ? (
          <div className="space-y-3">
            {Array.from({ length: 6 }).map((_, i) => (
              <Skeleton key={i} className="h-10 w-full" />
            ))}
          </div>
        ) : rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">Nothing to show.</p>
        ) : (
          <ul className="max-h-[55vh] divide-y divide-border overflow-y-auto rounded-lg border border-border">
            {rows.map((r) => {
              const body = (
                <>
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium text-foreground">{r.primary}</p>
                    {r.secondary && <p className="truncate text-xs text-muted-foreground">{r.secondary}</p>}
                  </div>
                  {r.meta && <p className="shrink-0 text-[11px] text-subtle-foreground">{r.meta}</p>}
                </>
              );
              return (
                <li key={r.key}>
                  {r.to ? (
                    <Link
                      to={r.to}
                      onClick={() => onOpenChange(false)}
                      className="flex items-center gap-4 px-4 py-3 transition-colors hover:bg-muted"
                    >
                      {body}
                    </Link>
                  ) : (
                    <div className="flex items-center gap-4 px-4 py-3">{body}</div>
                  )}
                </li>
              );
            })}
          </ul>
        )}

        {(hidden > 0 || viewAll) && rows && rows.length > 0 && (
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span>{hidden > 0 ? `Showing ${rows.length} of ${total?.toLocaleString()}` : ""}</span>
            {viewAll && (
              <Link
                to={viewAll.to}
                onClick={() => onOpenChange(false)}
                className="font-medium text-brand underline-offset-4 hover:underline"
              >
                {viewAll.label} →
              </Link>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
