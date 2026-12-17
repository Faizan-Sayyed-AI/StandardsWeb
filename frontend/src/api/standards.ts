import api from "@/lib/axios";

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface Standard {
  id: string;
  iso_reference: string;
  title: string;
  edition: string | null;
  tc_committee: string | null;
  standards_body: string | null;
  status: string;
  stage_code: string | null;
  stage_name: string | null;
  published_date: string | null;
  is_purchased: boolean;
  parent_standard_id: string | null;
  updated_at: string;
  created_at: string;
  // Derived server-side (standard_service.get_purchasability) — the UI holds
  // no ISO stage logic of its own.
  is_draft: boolean;
  document_count: number;
  can_upload: boolean;
  can_purchase: boolean;
  purchase_blocked_reason: string | null;
}

export interface StandardDetail extends Standard {
  purchased_at: string | null;
  purchase_notes: string | null;
  external_url: string | null;
  source_feed_id: string | null;
  amendments: Standard[];
  description: string | null;
}

export interface HistoryItem {
  id: string;
  standard_id: string;
  event_type: string;
  source: string;
  old_value: Record<string, unknown> | null;
  new_value: Record<string, unknown>;
  triggered_by: string | null;
  notes: string | null;
  created_at: string;
}

export interface StandardVersion {
  id: string;
  iso_reference: string;
  stage_code: string | null;
  stage_name: string | null;
  status: string;
  published_date: string | null;
  edition: string | null;
  is_purchased: boolean;
}

export interface StandardGrouped extends Standard {
  base_reference: string | null;
  versions: StandardVersion[];
  versions_count: number;
}

export interface StandardsListParams {
  page?: number;
  page_size?: number;
  search?: string;
  status?: string;
  tc_committee?: string;
  standards_body?: string;
  stage?: string;
  is_purchased?: boolean;
  /** Hide standards with no edition (a hierarchy head is kept regardless). */
  require_edition?: boolean;
  sort_by?: string;
  sort_order?: "asc" | "desc";
  grouped?: boolean;
}

export async function listStandards(params: StandardsListParams = {}): Promise<Page<StandardGrouped>> {
  const { data } = await api.get<Page<StandardGrouped>>("/api/v1/standards", { params });
  return data;
}

export async function listCommittees(): Promise<string[]> {
  const { data } = await api.get<string[]>("/api/v1/standards/committees");
  return data;
}

export interface StandardCreatePayload {
  iso_reference: string;
  title: string;
  standards_body: string;
  edition?: string;
  tc_committee?: string;
  status?: string;
  published_date?: string;
  external_url?: string;
}

export async function listStandardsBodies(): Promise<string[]> {
  const { data } = await api.get<string[]>("/api/v1/standards/standards-bodies");
  return data;
}

export async function createStandard(payload: StandardCreatePayload): Promise<StandardDetail> {
  const { data } = await api.post<StandardDetail>("/api/v1/standards", payload);
  return data;
}

export async function getStandard(id: string): Promise<StandardDetail> {
  const { data } = await api.get<StandardDetail>(`/api/v1/standards/${id}`);
  return data;
}

export async function getStandardHistory(
  id: string,
  page = 1,
  pageSize = 20
): Promise<Page<HistoryItem>> {
  const { data } = await api.get<Page<HistoryItem>>(`/api/v1/standards/${id}/history`, {
    params: { page, page_size: pageSize },
  });
  return data;
}

export interface RevisionChange {
  location: string;
  topic: string;
  change: "new" | "revised" | "removed" | "clarified";
  detail: string;
}

export interface RevisionSummary {
  kind: "edition" | "amendment" | "corrigendum";
  compared_to_reference: string;
  summary: string;
  changes: RevisionChange[];
}

export async function getRevisionSummary(id: string): Promise<RevisionSummary | null> {
  const { data } = await api.get<RevisionSummary | null>(`/api/v1/standards/${id}/revision-summary`);
  return data ?? null;
}

export async function purchaseStandard(id: string, notes?: string): Promise<StandardDetail> {
  const { data } = await api.post<StandardDetail>(`/api/v1/standards/${id}/purchase`, {
    purchase_notes: notes,
  });
  return data;
}

