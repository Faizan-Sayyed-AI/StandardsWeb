import api from "@/lib/axios";
import type { Page } from "@/api/standards";

/**
 * An alert means something happened to a standard we have purchased.
 * critical = withdrawn / replaced (act now); warning = revised / amended / status change.
 */
export interface Alert {
  id: string;
  event_type: "withdrawn" | "replaced" | "updated" | "amended" | "status_change" | string;
  severity: "critical" | "warning" | "info";
  title: string;
  label: string;
  body: string;
  is_acknowledged: boolean;
  created_at: string;
  standard_id: string | null;
  standard_reference: string | null;
  standard_title: string | null;
  standard_status: string | null;
}

export interface AlertSummary {
  open: number;
  critical_open: number;
  important_open: number;
  acknowledged: number;
}

export type AlertState = "open" | "acknowledged" | "all";

export async function getAlertSummary(): Promise<AlertSummary> {
  const { data } = await api.get<AlertSummary>("/api/v1/alerts/summary");
  return data;
}

export async function listAlerts(
  state: AlertState = "open",
  page = 1,
  pageSize = 100
): Promise<Page<Alert>> {
  const { data } = await api.get<Page<Alert>>("/api/v1/alerts", {
    params: { state, page, page_size: pageSize },
  });
  return data;
}

export async function acknowledgeAlert(id: string): Promise<Alert> {
  const { data } = await api.post<Alert>(`/api/v1/alerts/${id}/acknowledge`);
  return data;
}

export async function acknowledgeAllAlerts(): Promise<{ acknowledged: number }> {
  const { data } = await api.post<{ acknowledged: number }>("/api/v1/alerts/acknowledge-all");
  return data;
}
