import api from "@/lib/axios";

export interface DashboardStats {
  total_standards: number;
  active_standards: number;
  /** Every purchased standard, including superseded editions. */
  purchased_standards: number;
  /**
   * The purchased subset of `total_standards`. Use this — not
   * `purchased_standards` — whenever a purchase count is shown as a share of
   * the library, since only this one shares that denominator's population.
   */
  purchased_current_standards: number;
  total_feeds: number;
  enabled_feeds: number;
  events_last_7_days: number;
  open_alerts: number;
  critical_open_alerts: number;
}

export async function getDashboardStats(): Promise<DashboardStats> {
  const { data } = await api.get<DashboardStats>("/api/v1/dashboard/stats");
  return data;
}

export interface RecentEvent {
  id: string;
  standard_id: string;
  iso_reference: string;
  title: string;
  event_type: string;
  created_at: string;
}

export async function getRecentEvents(
  days = 7,
  limit = 50
): Promise<{ items: RecentEvent[]; total: number }> {
  const { data } = await api.get<{ items: RecentEvent[]; total: number }>(
    "/api/v1/dashboard/events",
    { params: { days, limit } }
  );
  return data;
}
