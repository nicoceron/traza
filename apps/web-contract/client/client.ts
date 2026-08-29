import type {
  AgentRunState,
  ClientConfiguration,
  CreateCaseRequest,
  CreateReportRequest,
  ErrorEnvelope,
  MetricRunBody,
  ReportArtifactDownload,
  RequestOptions,
} from "./types.js";

type QueryValue = string | number | boolean | null | undefined | readonly string[];

export class CpdiApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly traceId: string | null,
    public readonly envelope: ErrorEnvelope | null,
  ) {
    super(envelope?.error.safe_message ?? `CPDI request failed with HTTP ${status}`);
    this.name = "CpdiApiError";
  }
}

export class CpdiTransportError extends Error {
  constructor(
    public readonly code: "API_NETWORK_ERROR" | "API_REQUEST_ABORTED",
    cause: unknown,
  ) {
    super(code, { cause });
    this.name = "CpdiTransportError";
  }
}

export class MemoryBearerToken {
  #value: string | null = null;

  set(value: string): void {
    if (!value || /\s/.test(value)) throw new Error("INVALID_BEARER_TOKEN");
    this.#value = value;
  }

  clear(): void {
    this.#value = null;
  }

  get = (): string | null => this.#value;
}

export class PublicApiClient {
  readonly #baseUrl: string;
  readonly #releaseId: string;
  readonly #tokenProvider: ClientConfiguration["tokenProvider"];
  readonly #fetch: typeof globalThis.fetch;

  constructor(configuration: ClientConfiguration) {
    const parsed = new URL(configuration.baseUrl);
    if (parsed.username || parsed.password || parsed.search || parsed.hash) {
      throw new Error("CPDI_API_ORIGIN_INVALID");
    }
    if (parsed.protocol !== "https:" && parsed.hostname !== "localhost" && parsed.hostname !== "127.0.0.1") {
      throw new Error("CPDI_API_HTTPS_REQUIRED");
    }
    if (!configuration.releaseId) throw new Error("CPDI_RELEASE_ID_REQUIRED");
    this.#baseUrl = configuration.baseUrl.replace(/\/$/, "");
    this.#releaseId = configuration.releaseId;
    this.#tokenProvider = configuration.tokenProvider;
    this.#fetch = configuration.fetch ?? globalThis.fetch.bind(globalThis);
  }

  #url(path: string, query?: Record<string, QueryValue>): string {
    const url = new URL(`${this.#baseUrl}${path}`);
    for (const [key, raw] of Object.entries(query ?? {})) {
      if (raw === undefined || raw === null || raw === "") continue;
      for (const value of Array.isArray(raw) ? raw : [raw]) url.searchParams.append(key, String(value));
    }
    return url.toString();
  }

  async #request<T>(
    method: "GET" | "POST",
    path: string,
    options: RequestOptions & { query?: Record<string, QueryValue>; body?: unknown } = {},
  ): Promise<T> {
    const token = await this.#tokenProvider();
    const headers = new Headers({ Accept: "application/json", "X-CPDI-Release-ID": this.#releaseId });
    if (token) headers.set("Authorization", `Bearer ${token}`);
    if (options.idempotencyKey) headers.set("Idempotency-Key", options.idempotencyKey);
    if (options.purposeCode) headers.set("X-Purpose-Code", options.purposeCode);
    if (options.body !== undefined) headers.set("Content-Type", "application/json");
    let response: Response;
    try {
      response = await this.#fetch(this.#url(path, options.query), {
        method,
        headers,
        credentials: "omit",
        cache: "no-store",
        redirect: "error",
        ...(options.signal ? { signal: options.signal } : {}),
        ...(options.body === undefined ? {} : { body: JSON.stringify(options.body) }),
      });
    } catch (error) {
      const aborted = options.signal?.aborted || (error instanceof DOMException && error.name === "AbortError");
      throw new CpdiTransportError(aborted ? "API_REQUEST_ABORTED" : "API_NETWORK_ERROR", error);
    }
    if (!response.ok) {
      const contentType = response.headers.get("content-type") ?? "";
      const envelope = contentType.includes("application/json")
        ? ((await response.json()) as ErrorEnvelope)
        : null;
      throw new CpdiApiError(response.status, response.headers.get("x-trace-id"), envelope);
    }
    return (await response.json()) as T;
  }

  catalogSearch = <T>(query: Record<string, QueryValue>, options?: RequestOptions) =>
    this.#request<T>("GET", "/v1/catalog/assets", { ...options, query });
  catalogGetAsset = <T>(assetId: string, options?: RequestOptions) =>
    this.#request<T>("GET", `/v1/catalog/assets/${encodeURIComponent(assetId)}`, options);
  catalogGetRevisions = <T>(assetId: string, query: Record<string, QueryValue>, options?: RequestOptions) =>
    this.#request<T>("GET", `/v1/catalog/assets/${encodeURIComponent(assetId)}/revisions`, { ...options, query });
  catalogCoverage = <T>(query: Record<string, QueryValue>, options?: RequestOptions) =>
    this.#request<T>("GET", "/v1/catalog/coverage", { ...options, query });
  healthLive = <T>(options?: RequestOptions) => this.#request<T>("GET", "/health/live", options);
  healthReady = <T>(options?: RequestOptions) => this.#request<T>("GET", "/health/ready", options);
  healthStartup = <T>(options?: RequestOptions) => this.#request<T>("GET", "/health/startup", options);
  documentSearch = <T>(query: Record<string, QueryValue>, options?: RequestOptions) =>
    this.#request<T>("GET", "/v1/search/documents", { ...options, query });
  geographyList = <T>(query: Record<string, QueryValue>, options?: RequestOptions) =>
    this.#request<T>("GET", "/v1/geographies", { ...options, query });
  geographyProfile = <T>(id: string, query: Record<string, QueryValue>, options?: RequestOptions) =>
    this.#request<T>("GET", `/v1/geographies/${encodeURIComponent(id)}/profile`, { ...options, query });
  entitySearch = <T>(query: Record<string, QueryValue>, options?: RequestOptions) =>
    this.#request<T>("GET", "/v1/entities", { ...options, query });
  entityGet = <T>(id: string, options?: RequestOptions) =>
    this.#request<T>("GET", `/v1/entities/${encodeURIComponent(id)}`, options);
  entityRelationships = <T>(id: string, query: Record<string, QueryValue>, options?: RequestOptions) =>
    this.#request<T>("GET", `/v1/entities/${encodeURIComponent(id)}/relationships`, { ...options, query });
  metricList = <T>(query: Record<string, QueryValue>, options?: RequestOptions) =>
    this.#request<T>("GET", "/v1/metrics", { ...options, query });
  metricRun = <T>(id: string, body: MetricRunBody, options: RequestOptions) =>
    this.#request<T>("POST", `/v1/metrics/${encodeURIComponent(id)}:run`, { ...options, body });
  queryExecute = <T>(body: unknown, options?: RequestOptions) =>
    this.#request<T>("POST", "/v1/query", { ...options, body });
  reportCreate = <T>(body: CreateReportRequest, options: RequestOptions) =>
    this.#request<T>("POST", "/v1/reports", { ...options, body });
  reportGet = <T>(id: string, options?: RequestOptions) =>
    this.#request<T>("GET", `/v1/reports/${encodeURIComponent(id)}`, options);
  caseList = <T>(query: Record<string, QueryValue>, options?: RequestOptions) =>
    this.#request<T>("GET", "/v1/cases", { ...options, query });
  caseGet = <T>(id: string, options?: RequestOptions) =>
    this.#request<T>("GET", `/v1/cases/${encodeURIComponent(id)}`, options);
  caseCreate = <T>(body: CreateCaseRequest, options: RequestOptions) =>
    this.#request<T>("POST", "/v1/cases", { ...options, body });
  caseAddNote = <T>(id: string, body: unknown, options: RequestOptions) =>
    this.#request<T>("POST", `/v1/cases/${encodeURIComponent(id)}/notes`, { ...options, body });
  anomalyList = <T>(query: Record<string, QueryValue>, options?: RequestOptions) =>
    this.#request<T>("GET", "/v1/anomalies", { ...options, query });
  anomalyReview = <T>(id: string, body: unknown, options: RequestOptions) =>
    this.#request<T>("POST", `/v1/anomalies/${encodeURIComponent(id)}:review`, { ...options, body });
  agentRun = <T>(body: unknown, options: RequestOptions) =>
    this.#request<T>("POST", "/v1/agent/runs", { ...options, body });
  agentGet = <T>(id: string, options?: RequestOptions) =>
    this.#request<T>("GET", `/v1/agent/runs/${encodeURIComponent(id)}`, options);

  async reportArtifact(id: string, kind: string, options: RequestOptions = {}): Promise<ReportArtifactDownload> {
    const token = await this.#tokenProvider();
    const headers = new Headers({ Accept: "application/octet-stream", "X-CPDI-Release-ID": this.#releaseId });
    if (token) headers.set("Authorization", `Bearer ${token}`);
    const response = await this.#fetch(
      this.#url(`/v1/reports/${encodeURIComponent(id)}/artifacts/${encodeURIComponent(kind)}`),
      {
        method: "GET",
        headers,
        credentials: "omit",
        cache: "no-store",
        redirect: "error",
        ...(options.signal ? { signal: options.signal } : {}),
      },
    );
    if (!response.ok) throw new CpdiApiError(response.status, response.headers.get("x-trace-id"), null);
    return {
      blob: await response.blob(),
      contentType: response.headers.get("content-type") ?? "application/octet-stream",
      contentDisposition: response.headers.get("content-disposition"),
      etag: response.headers.get("etag"),
    };
  }

  async *agentStream(id: string, intervalMs = 1000, signal?: AbortSignal): AsyncGenerator<AgentRunState> {
    if (intervalMs < 250) throw new Error("AGENT_POLL_INTERVAL_TOO_SMALL");
    let prior = "";
    while (!signal?.aborted) {
      const state = await this.agentGet<AgentRunState>(id, signal ? { signal } : {});
      const fingerprint = JSON.stringify(state);
      if (fingerprint !== prior) yield state;
      prior = fingerprint;
      if (["completed", "failed", "cancelled"].includes(state.status)) return;
      await new Promise<void>((resolve, reject) => {
        const timer = setTimeout(resolve, intervalMs);
        signal?.addEventListener("abort", () => { clearTimeout(timer); reject(signal.reason); }, { once: true });
      });
    }
  }
}
