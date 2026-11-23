export interface SalesKpis {
  total_orders: number; revenue_orders: number; cancelled_orders: number; units: number;
  gross_revenue: number; discounts: number; refunds: number; net_revenue: number;
  paid_amount: number; average_order_value: number;
}
export interface SalesDashboard {
  filters: { start: string; end: string; segment: string | null; grain: string };
  has_data: boolean;
  kpis: SalesKpis;
  previous: SalesKpis;
  series: { period: string; orders: number; revenue_orders: number; gross_revenue: number; discounts: number; refunds: number; net_revenue: number }[];
  top_products: { product_id: string; product_name: string; category: string; brand: string; units: number; orders: number; item_revenue: number }[];
  by_category: { category: string; units: number; item_revenue: number }[];
  by_status: { status: string; orders: number; order_value: number }[];
  by_segment: { segment: string; orders: number; net_revenue: number }[];
}
export interface CustomerKpis {
  total_customers: number; new_customers: number; active_customers: number; returning_customers: number;
  repeat_customers: number; customer_revenue: number; repeat_purchase_rate: number; revenue_per_customer: number;
}
export interface CustomerDashboard {
  filters: { start: string; end: string; segment: string | null };
  has_data: boolean;
  kpis: CustomerKpis;
  previous: CustomerKpis;
  monthly: { year_month: string; active_customers: number; new_customers: number; returning_customers: number; orders: number; net_revenue: number }[];
  by_segment: { segment: string; customers: number; active_customers: number; net_revenue: number }[];
  cohorts: { cohort_month: string; cohort_size: number; months: { offset: number; active_customers: number; retention_rate: number; net_revenue: number }[] }[];
  top_customers: { customer_id: string; customer_name: string; segment: string; country: string; orders: number; net_revenue: number; cohort_month: string }[];
}
export interface Overview {
  sources: { total: number; healthy: number };
  runs_24h: { success: number; failed: number; running: number };
  open_alerts: number;
  freshness: { fresh: number; stale: number; never: number };
  quality: { rows_checked: number; rows_quarantined: number; quarantine_total: number; valid_rate: number | null };
  last_transform: TransformRun | null;
  warehouse_updated_at: string | null;
  recent_failures: { run_id: number; source: string; dataset: string; error: string | null; at: string }[];
}
export interface Source {
  name: string; source_type: "csv" | "api"; config: Record<string, unknown>; datasets: string[] | null;
  ingest_mode: "historical" | "incremental"; schedule_minutes: number | null; status: string;
  last_tested_at: string | null; last_test_ok: boolean | null; last_test_message: string | null; created_at: string;
}
export interface Run {
  id: number; source: string; dataset: string; mode: string; status: string; attempt: number;
  retry_of_run_id: number | null; started_at: string; finished_at: string | null; rows_read: number;
  rows_stored: number; error_type: string | null; error_message: string | null; cursor_from: string | null;
}
export interface ValidationRun {
  id: number; ingest_run_id: number; source: string; dataset: string; status: string; started_at: string;
  finished_at: string | null; rows_checked: number; rows_valid: number; rows_quarantined: number;
  error_type: string | null; error_message: string | null;
}
export interface QualityResult { id: number; validation_run_id: number; rule: string; field: string; checked: number; failed: number }
export interface Checkpoint { source: string; dataset: string; cursor_value: string | null; run_id: number | null; updated_at: string }
export interface RunDetail extends Run {
  validation: ValidationRun | null; source_type: string | null; failed_step: "ingest" | "validate" | null;
  retryable: boolean; retry_blocked_reason: string | null; checkpoint: Checkpoint | null;
  attempts: Run[]; failed_rules: QualityResult[];
}
export interface TransformRun {
  id: number; status: string; started_at: string; finished_at: string | null; models_built: number;
  tests_passed: number; tests_failed: number; warnings?: number; error_message: string | null;
}
export interface Freshness { source: string; dataset: string; status: "fresh" | "stale" | "never"; last_good_at: string | null; age_hours: number | null; checkpoint: string | null }
export interface Alert {
  id: number; at: string; kind: string; severity: "critical" | "warning" | "info"; source: string | null;
  dataset: string | null; message: string; ref_type: string | null; ref_id: number | null; channel: string;
  delivered: boolean; delivery_error: string | null; acknowledged_at: string | null; acknowledged_by_id: number | null;
}
export interface QuarantineRecord {
  id: number; validation_run_id: number; ingest_run_id: number; source: string; dataset: string; raw_id: number;
  record_key: string | null; source_location: string | null; source_position: number | null;
  issues: { field: string; rule: string; message: string; value?: string | null }[];
  quarantined_at: string; payload: Record<string, unknown> | null;
}
export interface DatasetResult {
  dataset: string; ok: boolean; problem: string | null; run_id: number | null; rows_stored: number | null;
  validation_status: string | null; rows_valid: number | null; rows_quarantined: number | null;
  checkpoint: string | null; transform_status: string | null; transform_problem: string | null;
}
export const DATASETS = ["products", "customers", "orders", "order_items", "payments", "refunds", "inventory"] as const;
export const PARENTS: Record<string, string[]> = {
  products: [], customers: [], orders: ["customers"], order_items: ["orders", "products", "customers"],
  payments: ["orders", "customers"], refunds: ["orders", "customers"], inventory: ["products"],
};
