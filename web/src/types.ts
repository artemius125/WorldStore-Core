export type User = {
  id: string;
  name: string;
  role: string;
  owner: boolean;
  read: string[];
  write: string[];
  ids: string[] | null;
};

export type Attachment = {
  id: string;
  title: string;
  bytes: number | null;
  month?: number;
  order?: number;
  role?: string;
};

export type LibraryItem = {
  ref: string;
  type: string;
  sectionKey: string;
  sectionTitle: string;
  title: string;
  description: string;
  at: number;
  attachments: Attachment[];
  layout: 'document' | 'bank' | 'generic';
  summary?: string;
  doc_type?: string | null;
  doc_type_label?: string;
  page_count?: number | null;
  notes?: string | null;
  bank?: string | null;
  year?: number | null;
  file_count?: number;
  fields?: Record<string, unknown>;
};

export type Section = {
  key: string;
  title: string;
  type: string;
  description: string;
  count: number;
};

export type RecordsResponse = {
  sections: Section[];
  items: LibraryItem[];
};

export type TokenInfo = {
  digest: string;
  name: string;
  read: string[];
  write: string[];
  ids: string[] | null;
  created_at: string | null;
  expires_at: string | null;
  revoked_at: string | null;
};

export type MetricSample = {
  timestamp: number;
  cpu: number | null;
  host_cpu: number | null;
  ram: number | null;
  api_ram: number | null;
  db_ram: number | null;
  pg_disk: number | null;
  data_disk: number | null;
  disk_used: number | null;
  disk_free: number | null;
  disk_total: number | null;
  db_ms: number | null;
  p95_ms: number | null;
  errors: number | null;
  requests: number | null;
};

export type GrowthPoint = {
  timestamp: number;
  pg: number;
  data: number;
  free: number;
  ram: number;
  cpu: number;
};

export type WatchdogReport = {
  timestamp: number;
  stale: boolean;
  state: 'ok' | 'warning' | 'critical';
  issues: string[];
  events?: [number, string][];
  restarts_30d?: number;
  cert_days?: number;
};

export type IntegrityReport = {
  timestamp: number;
  stale: boolean;
  checked: number;
  total: number;
  errors: number;
  missing: number;
  corrupt: number;
  db_errors?: number;
  current_bytes?: number;
  history_bytes?: number;
  unlinked_bytes?: number;
  unlinked?: number;
  complete?: boolean;
  last_failed?: boolean;
  last_complete?: number;
};

export type GrowthReport = {
  timestamp: number;
  stale: boolean;
  days_left?: number | null;
  daily?: number | null;
  monthly?: number | null;
  history?: GrowthPoint[];
};

export type StatusData = {
  seq: number | null;
  rls: boolean | null;
  db_bytes: number | null;
  connections: number | null;
  db_ms: number;
  requests?: number;
  errors?: number;
  p95_ms?: number | null;
  rss_bytes?: number | null;
  host?: {
    total: number;
    available: number;
    swap: number;
    ticks?: number;
    idle?: number;
  } | null;
  disk_free: number | null;
  disk_used: number | null;
  disk_total: number | null;
  metrics_history?: MetricSample[];
  product?: {
    timestamp: number;
    cpu?: number;
    host_cpu?: number;
    ram?: number;
    api_ram?: number;
    db_ram?: number;
    pg_disk?: number;
    data_disk?: number;
    disk_at?: number;
    api_ok?: boolean;
    db_ok?: boolean;
    api_restarts?: number;
    db_restarts?: number;
  } | null;
  watchdog?: WatchdogReport | null;
  integrity?: IntegrityReport | null;
  growth?: GrowthReport | null;
  events?: [number, string, number, number, string?][] | null;
  records_by_kind?: { namespace: string; kind: string; count: number }[] | null;
  records_truncated?: boolean;
  uptime_s?: number;
};

export type StorageReport = {
  current_bytes: number;
  history_bytes: number;
  unlinked_bytes: number;
  files: number;
  missing: number;
};
