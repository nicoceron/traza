export type JsonScalar = string | number | boolean | null;
export type JsonValue = JsonScalar | JsonValue[] | { [key: string]: JsonValue };

export interface ErrorDetail {
  code: string;
  safe_message: string;
  retryable: boolean;
  field: string | null;
  details: Record<string, JsonValue>;
}

export interface ErrorEnvelope {
  contract_version: "1.0";
  trace_id: string;
  error: ErrorDetail;
}

export interface CursorPage<T> {
  items: T[];
  next_cursor: string | null;
}

export interface RequestOptions {
  signal?: AbortSignal;
  idempotencyKey?: string;
  purposeCode?: string;
}

export interface MetricRunBody {
  parameters: Record<string, JsonValue>;
  as_of?: string | null;
}

export interface CreateReportRequest {
  template_code: string;
  template_version: number;
  locale?: string;
  parameters: Record<string, JsonValue>;
}

export interface CreateCaseRequest {
  title: string;
  description?: string | null;
  purpose_code: string;
  classification?: "standard" | "sensitive";
}

export interface ClientConfiguration {
  baseUrl: string;
  releaseId: string;
  tokenProvider: () => string | null | Promise<string | null>;
  fetch?: typeof globalThis.fetch;
}

export interface AgentRunState {
  agent_run_id: string;
  status: string;
  result?: unknown;
}

export interface ReportArtifactDownload {
  blob: Blob;
  contentType: string;
  contentDisposition: string | null;
  etag: string | null;
}
