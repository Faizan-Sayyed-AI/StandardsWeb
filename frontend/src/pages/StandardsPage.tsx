import { Link } from "react-router-dom";
import { QueryError } from "@/components/QueryError";
import { apiErrorMessage } from "@/lib/apiError";
import { useState } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpen, ChevronDown, ChevronRight, ChevronUp, Loader2, Plus, Search, SlidersHorizontal, X } from "lucide-react";
import {
  createStandard, listCommittees, listStandards, listStandardsBodies,
  type StandardCreatePayload, type StandardGrouped, type StandardsListParams,
} from "@/api/standards";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from "@/components/ui/table";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription,
  DialogFooter,
} from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { useAuth } from "@/contexts/useAuth";
import { formatDate } from "@/lib/utils";

const STAGE_OPTIONS = [
  { label: "All Stages", value: "" },
  { label: "Published (60.60)", value: "60.60" },
  { label: "Confirmed (90.93)", value: "90.93" },
  { label: "Under Periodical Review (90.20)", value: "90.20" },
  { label: "Withdrawal (95.99)", value: "95.99" },
  { label: "Working Draft (20.x)", value: "20.x" },
  { label: "Committee Draft (30.x)", value: "30.x" },
  { label: "DIS (40.x)", value: "40.x" },
  { label: "FDIS (50.x)", value: "50.x" },
];

const SORT_OPTIONS = [
  { value: "published_date", label: "Stage Date" },
  { value: "iso_reference", label: "ISO Reference" },
  { value: "title", label: "Title" },
];

// Only offered while searching: orders results by how well they match (BM25).
const RELEVANCE_OPTION = { value: "relevance", label: "Relevance" };

const STANDARDS_BODY_OPTIONS = ["ISO", "IEC", "IEEE", "ASTM", "Other"];

const DEFAULT_CREATE_FORM: StandardCreatePayload = {
  iso_reference: "",
  title: "",
  standards_body: "ISO",
  edition: "",
  tc_committee: "",
  status: "active",
  published_date: "",
  external_url: "",
};

export function StandardsPage() {
  const navigate = useNavigate();
  const location = useLocation();
  // Handed to the detail page so its "Back to library" returns to this exact
  // view, filters and page included, instead of an unfiltered list.
  const backState = { backTo: `/standards${location.search}` };
  // Filters, sort and pagination live in the URL query string rather than
  // component state, so they survive navigating into a standard's detail page
  // and back (this component unmounts on navigation, which previously reset
  // every filter). It also makes a filtered view shareable and bookmarkable.
  const [searchParams, setSearchParams] = useSearchParams();

  const qp = (key: string, fallback = "") => searchParams.get(key) ?? fallback;

  const search = qp("q");
  // While a search is active the best match comes first, unless the user has
  // picked a sort of their own (it is kept in the URL, so it sticks).
  const searching = search.trim() !== "";

  const params: StandardsListParams = {
    page: Number(qp("page", "1")) || 1,
    page_size: Number(qp("page_size", "25")) || 25,
    // "relevance" only means something while searching; fall back once it is cleared.
    sort_by:
      !searching && qp("sort_by") === "relevance"
        ? "published_date"
        : qp("sort_by", searching ? "relevance" : "published_date"),
    sort_order: qp("sort_order", "desc") === "asc" ? "asc" : "desc",
    is_purchased: searchParams.has("purchased")
      ? searchParams.get("purchased") === "true"
      : undefined,
  };
  const showFilters = qp("filters") === "1";
  const committeeFilter = qp("committee");
  const stageFilter = qp("stage");
  const standardsBodyFilter = qp("body");
  // Standards with no edition are hidden by default — they are mostly
  // pre-publication drafts that clutter the library. That includes the parent
  // of a version hierarchy: if it has no edition, the whole group is hidden.
  // Child rows are never filtered, so an expanded hierarchy shows every
  // edition it contains.
  const viewAll = qp("all") === "1";

  /**
   * Merge updates into the query string. An empty string or undefined removes
   * the key, keeping the URL tidy. Any change resets to page 1 unless the
   * update sets `page` itself. replace:true so typing in the search box does
   * not push a history entry per keystroke.
   */
  const setQp = (
    updates: Record<string, string | number | boolean | undefined>,
    resetPage = true,
  ) => {
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (resetPage && updates.page === undefined) next.set("page", "1");
        for (const [key, value] of Object.entries(updates)) {
          if (value === undefined || value === "") next.delete(key);
          else next.set(key, String(value));
        }
        return next;
      },
      { replace: true },
    );
  };
  const [expandedGroups, setExpandedGroups] = useState<Set<string>>(new Set());

  const { isManager: canCreateStandard } = useAuth();
  const qc = useQueryClient();
  const [showCreate, setShowCreate] = useState(false);
  const [createForm, setCreateForm] = useState<StandardCreatePayload>(DEFAULT_CREATE_FORM);
  const [otherBody, setOtherBody] = useState("");
  const [createError, setCreateError] = useState<string | null>(null);

  const createMutation = useMutation({
    mutationFn: createStandard,
    onSuccess: (created) => {
      qc.invalidateQueries({ queryKey: ["standards", "list"] });
      setShowCreate(false);
      setCreateForm(DEFAULT_CREATE_FORM);
      setOtherBody("");
      setCreateError(null);
      navigate(`/standards/${created.id}`);
    },
    onError: (err: { response?: { data?: { detail?: string } } }) => {
      setCreateError(apiErrorMessage(err, "Failed to create standard"));
    },
  });



  const toggleGroup = (key: string) => {
    setExpandedGroups((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  const queryParams: StandardsListParams = {
    ...params,
    search: search.trim() || undefined,
    tc_committee: committeeFilter || undefined,
    standards_body: standardsBodyFilter || undefined,
    stage: stageFilter || undefined,
    require_edition: !viewAll,
  };

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["standards", "list", queryParams],
    queryFn: () => listStandards(queryParams),
    placeholderData: (prev) => prev,
  });

  // Independent of the current page/filters, so the dropdown always lists
  // every committee — not just the ones present on the currently loaded page.
  const { data: committees = [] } = useQuery({
    queryKey: ["standards", "committees"],
    queryFn: listCommittees,
  });

  // Independent of the current page/filters, same reasoning as the
  // committees dropdown above.
  const { data: standardsBodies = [] } = useQuery({
    queryKey: ["standards", "standards-bodies"],
    queryFn: listStandardsBodies,
  });

  const updateSort = (sortBy: string) => {
    setQp({
      sort_by: sortBy,
      sort_order:
        params.sort_by === sortBy
          ? params.sort_order === "asc"
            ? "desc"
            : "asc"
          : "desc",
    });
  };

  const renderSortIcon = (col: string) => {
    if (params.sort_by !== col) return <ChevronDown className="h-3 w-3 opacity-30" />;
    return params.sort_order === "asc" ? (
      <ChevronUp className="h-3 w-3 text-brand" />
    ) : (
      <ChevronDown className="h-3 w-3 text-brand" />
    );
  };

  const filterPill = (active: boolean) =>
    `rounded-full px-3 py-1 text-xs font-medium border transition-colors ${
      active
        ? "border-brand-line bg-brand-soft text-brand"
        : "border-border text-muted-foreground hover:border-border-strong"
    }`;

  const totalPages = data ? Math.ceil(data.total / (params.page_size ?? 25)) : 1;

  if (isError && !data) return <QueryError subject="standards" onRetry={refetch} />;

  return (
    <div className="flex flex-col gap-6">
      {/* Sticky top section: header, search, filters */}
      <div className="flex-shrink-0 space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between flex-wrap gap-4">
        <div>
          <h1 className="text-2xl font-bold text-foreground flex items-center gap-2">
            Standards library
          </h1>
          <p className="text-sm text-muted-foreground mt-1">
            {data
              ? `${data.total.toLocaleString()} standards${viewAll ? "" : " with an edition"}`
              : "Loading…"}
          </p>
        </div>
        {canCreateStandard && (
          <Button onClick={() => setShowCreate(true)} className="gap-2">
            <Plus className="h-4 w-4" />
            Add standard
          </Button>
        )}
      </div>

      {/* Search + filters bar */}
      <Card className="p-4">
        <div className="flex gap-3 flex-wrap">
          {/* Search */}
          <div className="relative flex-1 min-w-[min(100%,14rem)]">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
            <Input
              aria-label="Search standards"
              placeholder="Search reference, title, committee…"
              value={search}
              onChange={(e) => {
                setQp({ q: e.target.value });
              }}
              className="pl-9"
            />
            {search && (
              <button
                aria-label="Clear search"
                onClick={() => setQp({ q: undefined })}
                className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
              >
                <X className="h-4 w-4" />
              </button>
            )}
          </div>

          {/* Filter toggle */}
          <Button
            aria-expanded={showFilters}
            size="sm"
            onClick={() => setQp({ filters: showFilters ? undefined : "1" }, false)}
            className="gap-2 bg-gold text-foreground hover:bg-gold/85"
          >
            <SlidersHorizontal className="h-3.5 w-3.5" />
            Filters
          </Button>
        </div>

        {/* Expanded filters */}
        {showFilters && (
          <div className="mt-4 pt-4 border-t border-border space-y-3">
            {/* Committee dropdown | Stage dropdown | Purchased pills | Sort pills */}
            <div className="flex flex-wrap items-end gap-4">
              {/* Committee dropdown */}
              <div className="space-y-1">
                <p className="text-xs text-muted-foreground font-medium">Committee</p>
                <div className="relative">
                  <select
                    value={committeeFilter}
                    onChange={(e) => {
                      setQp({ committee: e.target.value });
                    }}
                    className="appearance-none min-w-[180px] cursor-pointer rounded-lg border border-input bg-background px-4 py-2 pr-8 text-sm text-foreground focus:border-brand-line focus:outline-none focus:ring-2 focus:ring-primary"
                  >
                    <option value="">All Committees</option>
                    {committees.map((c) => (
                      <option key={c} value={c}>{c}</option>
                    ))}
                  </select>
                  <ChevronDown className="pointer-events-none absolute right-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                </div>
              </div>

              {/* Standards Body dropdown */}
              <div className="space-y-1">
                <p className="text-xs text-muted-foreground font-medium">Body</p>
                <div className="relative">
                  <select
                    value={standardsBodyFilter}
                    onChange={(e) => {
                      setQp({ body: e.target.value });
                    }}
                    className="appearance-none min-w-[140px] cursor-pointer rounded-lg border border-input bg-background px-4 py-2 pr-8 text-sm text-foreground focus:border-brand-line focus:outline-none focus:ring-2 focus:ring-primary"
                  >
                    <option value="">All Bodies</option>
                    {standardsBodies.map((b) => (
                      <option key={b} value={b}>{b}</option>
                    ))}
                  </select>
                  <ChevronDown className="pointer-events-none absolute right-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                </div>
              </div>

              {/* Stage dropdown */}
              <div className="space-y-1">
                <p className="text-xs text-muted-foreground font-medium">Stage</p>
                <div className="relative">
                  <select
                    value={stageFilter}
                    onChange={(e) => {
                      setQp({ stage: e.target.value });
                    }}
                    className="appearance-none min-w-[200px] cursor-pointer rounded-lg border border-input bg-background px-4 py-2 pr-8 text-sm text-foreground focus:border-brand-line focus:outline-none focus:ring-2 focus:ring-primary"
                  >
                    {STAGE_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>{opt.label}</option>
                    ))}
                  </select>
                  <ChevronDown className="pointer-events-none absolute right-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                </div>
              </div>

              {/* Purchased pills */}
              <div className="space-y-1">
                <p className="text-xs text-muted-foreground font-medium">Purchased</p>
                <div className="flex gap-1.5">
                  {[
                    { label: "All", val: undefined },
                    { label: "Yes", val: true },
                    { label: "No", val: false },
                  ].map(({ label, val }) => (
                    <button
                      key={label}
                      onClick={() =>
                        setQp({ purchased: val })
                      }
                      className={filterPill(params.is_purchased === val)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              {/* Editions */}
              <div className="space-y-1">
                <p className="text-xs text-muted-foreground font-medium">Editions</p>
                <label
                  className="flex h-[38px] cursor-pointer select-none items-center gap-2 rounded-lg border border-input bg-background px-3 text-sm text-foreground"
                  title="Include standards that have no edition, such as pre-publication drafts"
                >
                  <input
                    type="checkbox"
                    checked={viewAll}
                    onChange={(e) => setQp({ all: e.target.checked ? "1" : undefined })}
                    className="h-4 w-4 cursor-pointer accent-primary"
                  />
                  View all standards
                </label>
              </div>

              {/* Sort pills */}
              <div className="space-y-1">
                <p className="text-xs text-muted-foreground font-medium">Sort by</p>
                <div className="flex gap-1.5 flex-wrap">
                  {(searching ? [RELEVANCE_OPTION, ...SORT_OPTIONS] : SORT_OPTIONS).map((opt) => (
                    <button
                      key={opt.value}
                      onClick={() => updateSort(opt.value)}
                      className={`flex items-center gap-1 ${filterPill(params.sort_by === opt.value)}`}
                    >
                      {opt.label}
                      {params.sort_by === opt.value && opt.value !== "relevance" && renderSortIcon(opt.value)}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </div>
        )}
      </Card>
      </div>

      {/* Table — independently scrollable, fills remaining height */}
      <Card className="flex flex-1 min-h-0 flex-col overflow-hidden">
        <div className="divide-y sm:hidden">
          {isLoading && <p role="status" className="p-4">Loading standards…</p>}
          {data?.items.length === 0 && <p className="p-4 text-sm">No standards match the current filters.</p>}
          {data?.items.map(standard => (
            <article key={standard.id} className="space-y-2 p-4">
              <Link className="block font-semibold text-brand" to={`/standards/${standard.id}`} state={backState}>{standard.iso_reference}</Link>
              <p className="text-sm">{standard.title}</p>
              <p className="text-xs text-muted-foreground">{[standard.stage_name, standard.edition && `Edition ${standard.edition}`, standard.tc_committee, standard.standards_body, standard.published_date && formatDate(standard.published_date), standard.is_purchased && "Purchased"].filter(Boolean).join(" · ")}</p>
              {standard.versions_count > 1 && <details>
                <summary className="cursor-pointer py-2 text-sm text-brand">Earlier editions ({standard.versions_count - 1})</summary>
                {standard.versions.filter(version => version.id !== standard.id).map(version => (
                  <Link className="block border-t py-2 text-sm text-brand" key={version.id} to={`/standards/${version.id}`} state={backState}>
                    {version.iso_reference} · {version.edition ?? "No edition"}
                  </Link>
                ))}
              </details>}
            </article>
          ))}
        </div>
        <Table containerClassName="hidden sm:block flex-1 min-h-0 overflow-y-auto">
          <TableHeader className="sticky top-0 z-10 bg-gold">
            <TableRow className="border-b border-border hover:bg-transparent">
              <TableHead className="w-8" />
              <TableHead>
                <button
                  className="flex items-center gap-1 hover:text-foreground"
                  onClick={() => updateSort("iso_reference")}
                >
                  Reference {renderSortIcon("iso_reference")}
                </button>
              </TableHead>
              <TableHead>
                <button
                  className="flex items-center gap-1 hover:text-foreground"
                  onClick={() => updateSort("title")}
                >
                  Title {renderSortIcon("title")}
                </button>
              </TableHead>
              <TableHead className="w-28">Committee</TableHead>
              <TableHead className="w-48">Stage</TableHead>
              <TableHead className="w-24">Edition</TableHead>
              <TableHead className="w-32">
                <button
                  className="flex items-center gap-1 hover:text-foreground"
                  onClick={() => updateSort("published_date")}
                >
                  Stage Date {renderSortIcon("published_date")}
                </button>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {isLoading ? (
              Array.from({ length: 10 }).map((_, i) => (
                <TableRow key={i}>
                  <TableCell><Skeleton className="h-4 w-4" /></TableCell>
                  <TableCell><Skeleton className="h-4 w-24" /></TableCell>
                  <TableCell><Skeleton className="h-4 w-64" /></TableCell>
                  <TableCell><Skeleton className="h-4 w-16" /></TableCell>
                  <TableCell><Skeleton className="h-4 w-24" /></TableCell>
                  <TableCell><Skeleton className="h-4 w-12" /></TableCell>
                  <TableCell><Skeleton className="h-4 w-20" /></TableCell>
                </TableRow>
              ))
            ) : (data?.items.length ?? 0) === 0 ? (
              <TableRow>
                <TableCell colSpan={7} className="py-16 text-center">
                  <div className="flex flex-col items-center gap-3">
                    <BookOpen className="h-10 w-10 text-subtle-foreground" />
                    <p className="text-sm font-medium text-muted-foreground">
                      No standards match the current filters
                    </p>
                    <p className="text-xs text-subtle-foreground">
                      Try adjusting your search or filter criteria
                    </p>
                  </div>
                </TableCell>
              </TableRow>
            ) : (
              (data?.items ?? []).flatMap((std: StandardGrouped) => {
                const groupKey = std.base_reference ?? std.id;
                const hasVersions = std.versions_count > 1;
                const expanded = hasVersions && expandedGroups.has(groupKey);

                const primaryRow = (
                  <TableRow
                    key={std.id}
                    className="cursor-pointer hover:bg-muted transition-colors"
                    onClick={() => navigate(`/standards/${std.id}`, { state: backState })}
                  >
                    <TableCell onClick={(e) => e.stopPropagation()}>
                      {hasVersions && (
                        <button
                          onClick={() => toggleGroup(groupKey)}
                          aria-expanded={expanded}
                          aria-label={`${expanded ? "Hide" : "Show"} ${
                            std.versions_count - 1
                          } earlier editions of ${std.iso_reference}`}
                          className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full border px-2 py-0.5 text-[11px] font-medium transition-colors ${
                            expanded
                              ? "border-brand-line bg-brand-soft text-brand"
                              : "border-border-strong bg-secondary text-muted-foreground hover:text-foreground"
                          }`}
                        >
                          {expanded ? (
                            <ChevronDown className="h-3 w-3 shrink-0" />
                          ) : (
                            <ChevronRight className="h-3 w-3 shrink-0" />
                          )}
                          {std.versions_count - 1} earlier
                        </button>
                      )}
                    </TableCell>
                    <TableCell>
                      <div className="flex items-center gap-2">
                        <Link className="whitespace-nowrap font-mono text-xs font-bold text-brand hover:underline" to={`/standards/${std.id}`} onClick={event => event.stopPropagation()}>
                          {std.iso_reference}
                        </Link>
                        {/* The group's newest edition — says so, so the older
                            rows below it are unambiguous once expanded. */}
                        {hasVersions && (
                          <span className="shrink-0 rounded-full border border-brand-line bg-brand-soft px-1.5 py-px text-[9px] font-semibold uppercase tracking-wide text-brand">
                            Current
                          </span>
                        )}
                      </div>
                    </TableCell>
                    <TableCell className="max-w-xs">
                      <p className="truncate text-foreground">{std.title}</p>
                      <div className="flex items-center gap-1.5 mt-0.5">
                        {std.standards_body && (
                          <Badge variant="secondary" className="text-[9px] py-0 px-1.5">
                            {std.standards_body}
                          </Badge>
                        )}
                        {std.is_purchased && (
                          <span className="inline-flex items-center bg-success-soft text-success text-[10px] px-2 py-0.5 rounded-full border border-success-line">
                            ✓ Purchased
                          </span>
                        )}
                      </div>
                    </TableCell>
                    <TableCell>
                      <span className="text-xs text-muted-foreground">
                        {std.tc_committee ?? "—"}
                      </span>
                    </TableCell>
                    <TableCell>
                      {std.stage_name ? (
                        <Badge variant="secondary" className="text-[10px] font-medium py-0.5 px-2 text-left leading-normal whitespace-normal">
                          {std.stage_name}
                        </Badge>
                      ) : (
                        <span className="text-xs text-muted-foreground">—</span>
                      )}
                    </TableCell>
                    <TableCell>
                      <span className="text-xs text-muted-foreground">{std.edition ?? "—"}</span>
                    </TableCell>
                    <TableCell className="text-xs text-muted-foreground">
                      {formatDate(std.published_date)}
                    </TableCell>
                  </TableRow>
                );

                if (!expanded) return [primaryRow];

                // Newest first, then back through the previous editions — the
                // API already returns them in that order. Depth is carried by
                // the tinted row and the indented reference, not by glyphs.
                const versionRows = std.versions.map((v) => (
                  <TableRow
                    key={v.id}
                    className="cursor-pointer bg-muted/60 transition-colors hover:bg-muted"
                    onClick={() => navigate(`/standards/${v.id}`, { state: backState })}
                  >
                    <TableCell className="py-2" />
                    <TableCell className="py-2 pl-6">
                      <Link className="whitespace-nowrap font-mono text-xs font-medium text-muted-foreground hover:text-foreground hover:underline" to={`/standards/${v.id}`} onClick={event => event.stopPropagation()}>
                          {v.iso_reference}
                        </Link>
                    </TableCell>
                    <TableCell colSpan={2} className="py-2" />
                    <TableCell className="py-2">
                      {v.stage_name ? (
                        <Badge variant="secondary" className="text-[10px] font-medium py-0.5 px-2 text-left leading-normal whitespace-normal">
                          {v.stage_name}
                        </Badge>
                      ) : (
                        <span className="text-xs text-muted-foreground">—</span>
                      )}
                    </TableCell>
                    {/* The edition is the spine of the hierarchy, so it is
                        filled in on child rows too, not left blank. */}
                    <TableCell className="tabular py-2 text-xs font-medium text-muted-foreground">
                      {v.edition ?? "—"}
                    </TableCell>
                    <TableCell className="py-2 text-xs text-subtle-foreground">
                      {formatDate(v.published_date)}
                    </TableCell>
                  </TableRow>
                ));

                return [primaryRow, ...versionRows];
              })
            )}
          </TableBody>
        </Table>

        {/* Pagination */}
        {data && totalPages > 1 && (
          <div className="flex items-center justify-between border-t border-border px-6 py-3">
            <p className="text-xs text-muted-foreground">
              Showing {(((params.page ?? 1) - 1) * (params.page_size ?? 25)) + 1}–
              {Math.min((params.page ?? 1) * (params.page_size ?? 25), data.total)} of{" "}
              {data.total}
            </p>
            <div className="flex gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={(params.page ?? 1) <= 1}
                onClick={() => setQp({ page: (params.page ?? 1) - 1 }, false)}
              >
                Previous
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={(params.page ?? 1) >= totalPages}
                onClick={() => setQp({ page: (params.page ?? 1) + 1 }, false)}
              >
                Next
              </Button>
            </div>
          </div>
        )}
      </Card>

      {/* Add standard Dialog */}
      <Dialog open={showCreate} onOpenChange={setShowCreate}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <BookOpen className="h-5 w-5 text-brand" />
              Add standard
            </DialogTitle>
            <DialogDescription>
              Manually add a standard from a body with no RSS feed (e.g. ASTM).
            </DialogDescription>
          </DialogHeader>

          {createError && (
            <div className="rounded-lg border border-danger-line bg-danger-soft px-4 py-2 text-sm text-danger">
              {createError}
            </div>
          )}

          <div className="space-y-4">
            <div className="space-y-1.5">
              <Label htmlFor="std-reference">Reference number</Label>
              <Input
                id="std-reference"
                placeholder="ASTM D638-14"
                value={createForm.iso_reference}
                onChange={(e) => setCreateForm((f) => ({ ...f, iso_reference: e.target.value }))}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="std-title">Title</Label>
              <Input
                id="std-title"
                placeholder="Standard Test Method for Tensile Properties of Plastics"
                value={createForm.title}
                onChange={(e) => setCreateForm((f) => ({ ...f, title: e.target.value }))}
              />
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div className="space-y-1.5">
                <Label htmlFor="std-body">Standards Body</Label>
                <select
                  id="std-body"
                  value={createForm.standards_body}
                  onChange={(e) => setCreateForm((f) => ({ ...f, standards_body: e.target.value }))}
                  className="flex h-9 w-full rounded-md border border-input bg-transparent px-3 py-1 text-sm shadow-sm transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring text-foreground"
                >
                  {STANDARDS_BODY_OPTIONS.map((b) => (
                    <option key={b} value={b}>{b}</option>
                  ))}
                </select>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="std-edition">Edition (optional)</Label>
                <Input
                  id="std-edition"
                  placeholder="2014"
                  value={createForm.edition ?? ""}
                  onChange={(e) => setCreateForm((f) => ({ ...f, edition: e.target.value }))}
                />
              </div>
            </div>

            {createForm.standards_body === "Other" && (
              <div className="space-y-1.5">
                <Label htmlFor="std-body-other">Body name</Label>
                <Input
                  id="std-body-other"
                  placeholder="e.g. BSI, DIN"
                  value={otherBody}
                  onChange={(e) => setOtherBody(e.target.value)}
                />
              </div>
            )}

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div className="space-y-1.5">
                <Label htmlFor="std-committee">Committee / Working Group (optional)</Label>
                <Input
                  id="std-committee"
                  placeholder="D20"
                  value={createForm.tc_committee ?? ""}
                  onChange={(e) => setCreateForm((f) => ({ ...f, tc_committee: e.target.value }))}
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="std-published">Published date (optional)</Label>
                <Input
                  id="std-published"
                  type="date"
                  value={createForm.published_date ?? ""}
                  onChange={(e) => setCreateForm((f) => ({ ...f, published_date: e.target.value }))}
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="std-url">External URL (optional)</Label>
              <Input
                id="std-url"
                placeholder="https://www.astm.org/d0638-14.html"
                value={createForm.external_url ?? ""}
                onChange={(e) => setCreateForm((f) => ({ ...f, external_url: e.target.value }))}
              />
            </div>
          </div>

          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => { setShowCreate(false); setCreateError(null); }}
            >
              Cancel
            </Button>
            <Button
              onClick={() => {
                const body = createForm.standards_body === "Other" ? otherBody : createForm.standards_body;
                createMutation.mutate({
                  ...createForm,
                  standards_body: body,
                  edition: createForm.edition || undefined,
                  tc_committee: createForm.tc_committee || undefined,
                  published_date: createForm.published_date || undefined,
                  external_url: createForm.external_url || undefined,
                });
              }}
              disabled={
                createMutation.isPending ||
                !createForm.iso_reference ||
                !createForm.title ||
                (createForm.standards_body === "Other" && !otherBody)
              }
              className="gap-2"
            >
              {createMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
              Add standard
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
