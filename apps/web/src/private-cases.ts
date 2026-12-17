import { z } from "zod";
import { privateRequestFetch } from "./customer-auth";
import { documentRoute } from "./document-paths";
import { reportRetentionRoute } from "./report-retention-paths";

export { principalSchema } from "./principal-contract";
const noteSchema = z.object({ note_id: z.string(), body: z.string(), author_id: z.string(), created_at: z.string() });
export const caseSummarySchema = z.object({ case_id: z.string(), tenant_id: z.string(), title: z.string(), status: z.string(), version: z.number() });
export const caseSchema = caseSummarySchema.extend({ recent_notes: z.array(noteSchema), description: z.string().nullable() });
export const casePageSchema = z.object({ items: z.array(caseSummarySchema), next_cursor: z.string().nullable() });
export type SavedCase = z.infer<typeof caseSchema>;
export type CaseSummary = z.infer<typeof caseSummarySchema>;

export class PrivateRequestError extends Error {
  constructor(code: string, readonly status: number) { super(code); }
}

export function safePrivateOrigin(url: string) {
  const origin = new URL(url);
  return origin.protocol === "https:" || (origin.protocol === "http:" && ["127.0.0.1", "localhost", "[::1]"].includes(origin.hostname));
}
/** Durable investigations: exact closed query parameters per route. */
function investigationQueryAllowed(pathname: string, key: string, value: string) {
  if (pathname === "/v1/investigations") return ["cursor", "limit"].includes(key);
  if (/^\/v1\/investigations\/[\w.:-]+$/.test(pathname)) return key === "version" && /^[1-9][0-9]{0,5}$/.test(value);
  if (/^\/v1\/investigation-runs\/[\w.:-]+\/observations$/.test(pathname)) return ["step_id", "cursor", "limit"].includes(key);
  if (/^\/v1\/investigation-operations\//.test(pathname)) return key === "request_sha256" && /^[a-f0-9]{64}$/.test(value);
  return false;
}
const libraryKeys = ["query", "kind", "owner", "assignee", "reviewer", "review", "disposition", "freshness", "updated_from", "updated_to", "limit", "cursor"];
export async function privateCaseRequest(token: string, path: string, body?: unknown, idempotency?: string, signal?: AbortSignal): Promise<unknown> {
  if (!safePrivateOrigin(window.location.origin)) throw new Error("PRIVATE_TRANSPORT_REQUIRES_HTTPS_OR_LOOPBACK");
  const target = new URL(path, window.location.origin);
  const relationshipRoute = /^\/v1\/workflows\/[\w.:-]+\/relationships(?:\/[\w.:-]+\/(?:review|withdraw))?$/.test(target.pathname);
  if (relationshipRoute) {
    const isRead = body === undefined && target.pathname.endsWith("/relationships");
    if (isRead ? !/^[1-9][0-9]*$/.test(target.searchParams.get("revision") ?? "") : body === undefined || Boolean(target.search)) throw new Error("PRIVATE_QUERY_INVALID");
  }
  const renewalRoute = /^\/v1\/workflows\/[\w.:-]+\/renewal-review(?:\/preview)?$/.test(target.pathname);
  if (renewalRoute && (body === undefined || target.search)) throw new Error("PRIVATE_QUERY_INVALID");
  const escalationRoute = /^\/v1\/workflows\/[\w.:-]+\/review-escalations(?:\/[\w.:-]+)?$/.test(target.pathname);
  if (escalationRoute && (body === undefined || target.search)) throw new Error("PRIVATE_QUERY_INVALID");
  const scenarioRoute = /^\/v1\/workflows\/[\w.:-]+\/scenario(?:-preview|-comparison)?$/.test(target.pathname);
  if (scenarioRoute && (body === undefined || target.search)) throw new Error("PRIVATE_QUERY_INVALID");
  const runRead = target.pathname === "/v1/unfinished-work" || /^\/v1\/watches\/[\w.:-]+\/occurrences\/[\w.:-]+$/.test(target.pathname) || /^\/v1\/workflows\/[\w.:-]+\/reports\/[\w.:-]+$/.test(target.pathname);
  if (runRead && body !== undefined) throw new Error("PRIVATE_PATH_INVALID");
  const reportRetention = reportRetentionRoute(target.pathname);
  if (reportRetention && (reportRetention.write !== (body !== undefined) || reportRetention.query.includes("request_sha256") && !/^[a-f0-9]{64}$/.test(target.searchParams.get("request_sha256") ?? ""))) throw new Error("PRIVATE_QUERY_INVALID");
  const documentQuery = documentRoute(target.pathname);
  const listPurgeOperation = /^\/v1\/private-list-purge-operations\/[a-f0-9-]{36}$/.test(target.pathname);
  const listRetentionRead = /^\/v1\/private-lists\/plist_[\w.:-]+\/retention\/(?:plan|receipt)$/.test(target.pathname);
  const listRetentionWrite = /^\/v1\/private-lists\/plist_[\w.:-]+\/retention\/purge$/.test(target.pathname);
  const listRetention = listPurgeOperation || listRetentionRead || listRetentionWrite;
  if (listRetentionRead && body !== undefined || listRetentionWrite && body === undefined || listPurgeOperation && (body !== undefined || !/^[a-f0-9]{64}$/.test(target.searchParams.get("request_sha256") ?? ""))) throw new Error("PRIVATE_QUERY_INVALID");
  const screeningRead = /^\/v1\/screening-operations\/[a-f0-9-]{36}$/.test(target.pathname);
  const screeningReconcile = /^\/v1\/screening-operations\/[a-f0-9-]{36}\/reconcile$/.test(target.pathname);
  if (screeningRead && (body !== undefined || !/^[a-f0-9]{64}$/.test(target.searchParams.get("request_sha256") ?? "")) || screeningReconcile && body === undefined) throw new Error("PRIVATE_QUERY_INVALID");
  const assignmentWrite = ["/v1/case-assignments", "/v1/case-assignments/preview"].includes(target.pathname);
  const assignmentRead = /^\/v1\/case-assignment-operations\/[a-f0-9-]{36}$/.test(target.pathname);
  const assignmentRoute = assignmentWrite || assignmentRead;
  if (assignmentWrite && body === undefined || assignmentRead && (body !== undefined || !/^[a-f0-9]{64}$/.test(target.searchParams.get("request_sha256") ?? ""))) throw new Error("PRIVATE_QUERY_INVALID");
  const reportView = /^\/v1\/workflows\/[\w.:-]+\/reports\/[\w.:-]+\/view$/.test(target.pathname);
  const reportCreate = /^\/v1\/workflows\/[\w.:-]+\/reports\/[\w.:-]+\/(?:redaction-preview|derivatives)$/.test(target.pathname);
  const reportDerivative = /^\/v1\/report-derivatives\/[\w.:-]+$/.test(target.pathname);
  const reportOperation = /^\/v1\/report-derivative-operations\/[a-f0-9-]{36}$/.test(target.pathname);
  const reportRoute = reportView || reportCreate || reportDerivative || reportOperation;
  if (reportView && (body !== undefined || !/^(?:0|[1-9][0-9]*)$/.test(target.searchParams.get("version") ?? "")) || reportCreate && body === undefined || reportDerivative && body !== undefined || reportOperation && (body !== undefined || !/^[a-f0-9]{64}$/.test(target.searchParams.get("request_sha256") ?? ""))) throw new Error("PRIVATE_QUERY_INVALID");
  if (/^\/v1\/webhooks\/changes\/[\w.:-]+\/deliveries$/.test(target.pathname) && body !== undefined) throw new Error("PRIVATE_PATH_INVALID");
  const changeHistory = /^\/v1\/changes\/[\w.:-]+\/history(?:\/[1-9][0-9]*)?$/.test(target.pathname);
  if (changeHistory && body !== undefined) throw new Error("PRIVATE_PATH_INVALID");
  // Portfolio watch coverage is a closed read; watches are created only through /v1/watches.
  if (/^\/v1\/portfolios\/[\w.:-]+\/watches$/.test(target.pathname) && body !== undefined) throw new Error("PRIVATE_PATH_INVALID");
  const commercialAssessment = /^\/v1\/workflows\/[\w.:-]+\/commercial-assessments$/.test(target.pathname);
  if (commercialAssessment && (body === undefined ? !/^[1-9][0-9]*$/.test(target.searchParams.get("revision") ?? "") : Boolean(target.search))) throw new Error("PRIVATE_QUERY_INVALID");
  const sourceImpact = /^\/v1\/workflows\/[\w.:-]+\/source-impact$/.test(target.pathname);
  if (sourceImpact && (body !== undefined || !/^[1-9][0-9]*$/.test(target.searchParams.get("revision") ?? ""))) throw new Error("PRIVATE_QUERY_INVALID");
  const onboarding = target.pathname === "/v1/identity/organizations";
  if (onboarding && (!token || body === undefined || target.search)) throw new Error("PRIVATE_PATH_INVALID");
  const profileCatalog = target.pathname === "/v1/profile-briefs/catalog";
  const profileWrite = ["/v1/profile-briefs", "/v1/profile-briefs/preview"].includes(target.pathname);
  const profileRoute = profileCatalog || profileWrite;
  if (profileCatalog && (body !== undefined || !/^geo-divipola-[0-9]{2}(?:[0-9]{3})?$/.test(target.searchParams.get("geography_id") ?? "")) || profileWrite && (body === undefined || Boolean(target.search))) throw new Error("PRIVATE_QUERY_INVALID");
  if (!path.startsWith("/v1/") || target.origin !== window.location.origin || target.hash || !onboarding && !profileRoute && !relationshipRoute && !renewalRoute && !escalationRoute && !scenarioRoute && !runRead && !reportRetention && !listRetention && !documentQuery && !screeningRead && !screeningReconcile && !reportRoute && !assignmentRoute && !changeHistory && !/^\/v1\/(?:me|review-queue(?:\/[\w.:-]+\/acknowledge)?|webhooks(?:\/(?:changes\/[\w.:-]+\/deliveries|config|deliveries|(?:operations|subscriptions|deliveries)\/[\w.:-]+(?:\/(?:attempts|revoke|redrive))?))?|service-accounts(?:\/[\w.:-]+(?:\/revoke)?)?|service-account-operations\/[\w.:-]+|identity-mappings(?:\/[\w.:-]+(?:\/(?:history|conflicts|observations|review))?)?|feedback(?:\/[\w.:-]+(?:\/(?:triage|history))?)?|policies(?:\/[\w.:-]+(?:\/(?:draft|publish|history))?)?|lifecycle\/(?:cases\/[\w.:-]+(?:\/(?:retention-plan|shares|holds(?:\/[\w.:-]+\/release)?))?|(?:shares|operations)\/[\w.:-]+(?:\/revoke)?|workspace\/offboard)|(?:portfolios|watches|changes)(?:\/[\w.:-]+(?:\/execute)?)?|portfolios\/[\w.:-]+\/watches|batches(?:\/import\/preview|\/[\w.:-]+(?:\/(?:cancel|resume|execute))?)?|usage|territory-briefs(?:\/preview)?|geo-briefs(?:\/preview)?|consumer-briefs(?:\/preview)?|published-consumer-briefs(?:\/(?:catalog|preview))?|scenarios(?:\/evaluate)?|cases(?:\/[\w.:-]+(?:\/(?:notes|opportunity))?)?|(?:case|workflow|repeat|policy|feedback|identity-mapping|draft)-operations\/[a-f0-9-]{36}|search|case-library|drafts(?:\/draft-[a-f0-9]{40}(?:\/discard)?)?|workspace\/members|workflows(?:\/[\w.:-]+(?:\/(?:history|readiness|source-impact|commercial-assessments|screening|directory|policy|private-lists|reports)(?:\/[\w.:-]+\/execute)?)?)?|reports\/[\w.:-]+|private-lists(?:\/plist_[\w.:-]+(?:\/(?:history|versions|affected-cases|entries(?:\/search|\/[\w.:-]+\/history)?|imports(?:\/preview)?|exports))?)?|private-list-operations\/[a-f0-9-]{36}|investigation-capabilities|investigations(?:\/[\w.:-]+(?:\/(?:plans|runs))?)?|investigation-runs\/[\w.:-]+(?:\/(?:observations|summary|attachments|cancel|resume|execute))?|investigation-operations\/[\w.:-]+)$/.test(target.pathname)) throw new Error("PRIVATE_PATH_INVALID");
  const parameters = new URLSearchParams({ path: target.pathname });
  for (const [key, value] of target.searchParams) {
    if (profileRoute) {
      if (!profileCatalog || !["geography_id", "as_of"].includes(key) || parameters.has(key) || key === "as_of" && !/^\d{4}-\d{2}-\d{2}$/.test(value)) throw new Error("PRIVATE_QUERY_INVALID");
      parameters.set(key, value); continue;
    }
    if (relationshipRoute) {
      if (key !== "revision" || parameters.has(key) || body !== undefined) throw new Error("PRIVATE_QUERY_INVALID");
      parameters.set(key, value); continue;
    }
    if (reportRetention) {
      if (!reportRetention.query.includes(key) || parameters.has(key)) throw new Error("PRIVATE_QUERY_INVALID");
      parameters.set(key, value); continue;
    }
    if (documentQuery) {
      if (!documentQuery.includes(key) || parameters.has(key) || (key === "request_sha256" && !/^[a-f0-9]{64}$/.test(value))) throw new Error("PRIVATE_QUERY_INVALID");
      parameters.set(key, value); continue;
    }
    const operation = /^\/v1\/(?:case|workflow|repeat|policy|feedback|identity-mapping|draft)-operations\//.test(target.pathname);
    const collection = ["/v1/workflows", "/v1/cases", "/v1/portfolios", "/v1/batches", "/v1/watches", "/v1/changes", "/v1/usage"].includes(target.pathname);
    const allowed = runRead ? target.pathname === "/v1/unfinished-work" && ["kind", "limit", "cursor"].includes(key) : commercialAssessment ? body === undefined && key === "revision" : listRetention ? listPurgeOperation && key === "request_sha256" : changeHistory ? target.pathname.endsWith("/history") && ["cursor", "limit"].includes(key) : target.pathname === "/v1/changes" ? ["cursor", "limit", "state", "owner", "case_id"].includes(key) : assignmentRoute ? assignmentRead && key === "request_sha256" : reportRoute ? (reportView ? key === "version" : reportOperation ? key === "request_sha256" : false) : screeningRead ? key === "request_sha256" : screeningReconcile ? false : sourceImpact ? key === "revision" : target.pathname.startsWith("/v1/private-list") ? (target.pathname.startsWith("/v1/private-list-operations/") ? key === "request_sha256" && /^[a-f0-9]{64}$/.test(value) : ["cursor", "limit", "revision", "before"].includes(key)) : target.pathname.startsWith("/v1/investigation") ? investigationQueryAllowed(target.pathname, key, value) : target.pathname === "/v1/search" ? key === "query" : target.pathname === "/v1/case-library" ? libraryKeys.includes(key) : target.pathname === "/v1/drafts" ? ["limit", "cursor"].includes(key) : target.pathname === "/v1/review-queue" ? ["query", "kind", "assignment", "owner", "review_state", "overdue", "freshness", "acknowledged", "limit", "cursor"].includes(key) : (["/v1/webhooks", "/v1/webhooks/deliveries"].includes(target.pathname) || /^\/v1\/webhooks\/changes\/[\w.:-]+\/deliveries$/.test(target.pathname)) ? ["after", "limit"].includes(key) : target.pathname === "/v1/service-accounts" ? ["limit", "offset"].includes(key) : target.pathname === "/v1/identity-mappings" || target.pathname.startsWith("/v1/identity-mappings/") ? ["subject_case_id", "cursor", "limit", "before", "revision"].includes(key) : target.pathname === "/v1/feedback" || target.pathname.startsWith("/v1/feedback/") ? ["case_id", "cursor", "limit", "before", "revision"].includes(key) : target.pathname.startsWith("/v1/policies") ? ["published_only", "revision", "before", "cursor", "limit"].includes(key) : target.pathname.startsWith("/v1/lifecycle/") ? ["limit", "offset"].includes(key) : operation ? key === "request_sha256" && /^[a-f0-9]{64}$/.test(value) : collection ? ["query", "kind", "limit", "cursor", "statuses", "due_only"].includes(key) || (target.pathname === "/v1/workflows" && key === "candidate_id" && /^company-candidate-[a-f0-9]{64}$/.test(value)) : target.pathname.endsWith("/history") ? ["limit", "cursor"].includes(key) : /^\/v1\/workflows\/[\w.:-]+$/.test(target.pathname) && key === "revision";
    if (!allowed || parameters.has(key)) throw new Error("PRIVATE_QUERY_INVALID");
    parameters.set(key, value);
  }
  if (/[\r\n]/.test(token)) throw new Error("PRIVATE_CREDENTIAL_REQUIRED");
  if (body !== undefined && !idempotency) throw new Error("PRIVATE_IDEMPOTENCY_REQUIRED");
  const response = await privateRequestFetch(token, `/api/cpdi-private?${parameters}`, {
    method: body === undefined ? "GET" : "POST", cache: "no-store", redirect: "error",
    headers: { ...(body === undefined ? {} : { "Content-Type": "application/json", "Idempotency-Key": idempotency! }) },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }), signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(25_000)]) : AbortSignal.timeout(25_000),
  });
  const payload = await response.json();
  if (!response.ok) {
    const code = payload?.error?.code;
    throw new PrivateRequestError(typeof code === "string" && /^[A-Z][A-Z_0-9]{1,80}$/.test(code) ? code : `PRIVATE_HTTP_${response.status}`, response.status);
  }
  return payload;
}
