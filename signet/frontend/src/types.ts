export type Id = string;
export interface Logic { match: "all" | "any"; rules: Rule[] }
export interface Rule { field: string; op: string; value?: unknown }

export interface Branding { display_name?: string | null; logo_url?: string | null; accent?: string | null; email_footer?: string | null }
export interface Me {
  id: Id; email: string; full_name: string; job_title: string | null; timezone: string | null;
  prefs: { theme?: "light" | "dark" | "system"; date_format?: string; email_muted?: string[] };
  department: string | null; must_change_password: boolean; max_upload_mb: number; has_password: boolean;
  mfa: { available: boolean; enabled: boolean; required: boolean; setup_required: boolean; recovery_codes_left: number; passkeys: boolean };
  permissions: string[]; roles: string[];
  organization: { id: Id; name: string; branding: Branding; timezone: string };
}

export interface PageSize { width: number; height: number; rotate: number }
export interface Version {
  id: Id; number: number; kind: string; note: string | null; sha256: string; size: number;
  pages: PageSize[]; signatures: unknown[]; created_at: string;
}
export interface FieldConfig {
  default?: string; placeholder?: string; tooltip?: string; font_size?: number; color?: string;
  align?: "left" | "center" | "right"; max_length?: number; pattern?: string; pattern_message?: string;
  min?: number; max?: number; options?: string[]; group?: string; formula?: string; date_format?: string;
  visible_if?: Logic; required_if?: Logic; [k: string]: unknown;
}
export interface Field {
  id: Id | null; key: string; label: string | null; type: string; page: number;
  x: number; y: number; w: number; h: number; required: boolean; config: FieldConfig;
  recipient_id: Id | null; source_name: string | null;
}
export interface Recipient {
  id: Id; role_key: string; name: string; email: string; user_id: Id | null; position: number;
  action: string; status: string; due_days: number | null; auth_method: string; has_access_code: boolean;
  viewed_at: string | null; completed_at: string | null; delegated_from_id: Id | null;
}
export interface DocSummary {
  id: Id; title: string; status: string; doc_type: string | null; owner: { id: Id; name: string };
  department: string | null; classification: { key: string; name: string }; due_at: string | null;
  expiration_date: string | null; sent_at: string | null; completed_at: string | null;
  created_at: string; updated_at: string; finalizing: boolean; favorite: boolean;
}
export interface Doc extends DocSummary {
  access: "metadata" | "view" | "manage"; description: string | null; message: string | null;
  amount: string | null; currency: string | null; metadata: Record<string, string | number | boolean | null>;
  routing: "sequential" | "parallel"; effective_date: string | null; classification_id: Id;
  department_id: Id | null; verification_code: string; current_version: Version | null;
  versions: Version[]; fields: Field[]; recipients: Recipient[]; workflow_version_id: Id | null;
  certificate_version_id: Id | null; round: number; closed_reason: string | null; retain_until: string | null;
  block_download: boolean;
}
export interface FormField {
  source_name: string; type: string; page: number; x: number; y: number; w: number; h: number;
  options: string[] | null; required: boolean; max_length: number | null; tooltip: string | null; filled: boolean;
}
export interface Paged<T> { items: T[]; total: number; page: number; size: number }
export interface Task {
  id: Id; recipient_id: Id; kind: string; status: string; outcome: string | null; opened_at: string;
  due_at: string | null; decided_at: string | null; overdue: boolean;
  document: { id: Id; title: string; status: string; owner: string; classification: string };
}
export interface Note { id: Id; kind: string; title: string; body: string | null; link: string | null; read: boolean; at: string }
export interface Person { id: Id; name: string; email: string; job_title: string | null; department: string | null }

export interface Structure {
  departments: { id: Id; name: string; business_unit_id: Id | null; head_user_id: Id | null }[];
  business_units: { id: Id; name: string }[];
  groups: { id: Id; name: string; external_id: string | null; role_id: Id | null; member_ids: Id[] }[];
  classifications: { id: Id; key: string; name: string; rank: number; enabled: boolean; policy: Record<string, unknown> }[];
}
export interface GraphNode { id: string; type: string; label: string; x: number; y: number; config: Record<string, unknown> }
export interface GraphEdge { id: string; source: string; target: string; branch: string | null }
export interface Participant { key: string; label: string; resolve: string; target_id: Id | null }
export interface Graph { participants: Participant[]; nodes: GraphNode[]; edges: GraphEdge[] }
export interface Workflow {
  id: Id; name: string; description: string | null; category: string | null; active: boolean; updated_at: string;
  published: { id: Id; number: number; at: string } | null; has_draft: boolean; asks: { key: string; label: string }[]; graph?: Graph;
  versions?: { id: Id; number: number; status: string; published_at: string | null }[];
}
export interface Role { key: string; label: string; action: string; position: number; auth_method: string; due_days: number | null }
export interface TemplateVersion { id: Id; number: number; status: string; roles: Role[]; fields: (Field & { role: string | null })[]; pages: number; page_sizes: PageSize[]; submitted_by: Id | null }
export interface Template {
  id: Id; name: string; description: string | null; category: string | null; shared: boolean; active: boolean;
  owner_id: Id; department_id: Id | null; updated_at: string; published: TemplateVersion | null;
  latest: { id: Id; number: number; status: string } | null; versions?: TemplateVersion[];
}
