"use strict";

// Closed same-origin gateway for customer sessions and operator bearer access.
const { upstreamBase, forwardingHeaders, retryAfter, encodeBody } = require("./cpdi-public.js");
const MAX_BODY = 60_000, MAX_RESPONSE = 2_000_000;
// Document uploads stream a bounded multipart body to the single declared upload route.
const MAX_UPLOAD = 10 * 1024 * 1024 + 64 * 1024, UPLOAD_PATH = "/v1/documents";
const MULTIPART = /^multipart\/form-data; ?boundary=([0-9A-Za-z'()+_,.\/:=?-]{1,70})$/;
const ID = "[A-Za-z0-9][A-Za-z0-9._:-]{0,127}";
const UUID = "[a-f0-9-]{36}";
// Tenant-private lists: search/CSV/entry text only in bounded JSON bodies, never in URLs.
const LIST = "plist_[A-Za-z0-9._:-]{1,120}";
const LIST_IMPORT_BODY = 1_200_000;
function bodyLimit(path) { if (["/v1/batches", "/v1/batches/preview", "/v1/batches/import/preview"].includes(path)) return 350_000; return new RegExp(`^/v1/private-lists/${LIST}/imports(?:/preview)?$`).test(path) ? LIST_IMPORT_BODY : MAX_BODY; }
function privateListPolicy(path, method) {
  if (new RegExp(`^/v1/private-list-purge-operations/${ID}$`).test(path) && method === "GET") return ["request_sha256"];
  if (new RegExp(`^/v1/private-lists/${LIST}/retention/(?:plan|receipt)$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/private-lists/${LIST}/retention/purge$`).test(path) && method === "POST") return [];
  if (path === "/v1/private-lists") return method === "GET" ? ["cursor", "limit"] : method === "POST" ? [] : null;
  if (new RegExp(`^/v1/private-list-operations/${ID}$`).test(path) && method === "GET") return ["request_sha256"];
  if (new RegExp(`^/v1/private-lists/${LIST}$`).test(path)) return method === "GET" ? ["revision"] : method === "POST" ? [] : null;
  if (new RegExp(`^/v1/private-lists/${LIST}/(?:history|versions)$`).test(path) && method === "GET") return ["before", "limit"];
  if (new RegExp(`^/v1/private-lists/${LIST}/affected-cases$`).test(path) && method === "GET") return ["cursor", "limit"];
  if (new RegExp(`^/v1/private-lists/${LIST}/entries/${ID}/history$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/private-lists/${LIST}/(?:entries|entries/search|imports|imports/preview|exports)$`).test(path) && method === "POST") return [];
  if (new RegExp(`^/v1/workflows/${ID}/private-lists$`).test(path) && method === "POST") return [];
  return null;
}
function policy(path, method) {
  if (new RegExp(`^/v1/workflows/${ID}/renewal-review(?:/preview)?$`).test(path) && method === "POST") return [];
  if (path === "/v1/profile-briefs/catalog" && method === "GET") return ["geography_id", "as_of"];
  if (["/v1/profile-briefs", "/v1/profile-briefs/preview"].includes(path) && method === "POST") return [];
  if (new RegExp(`^/v1/workflows/${ID}/review-escalations(?:/${ID})?$`).test(path) && method === "POST") return [];
  if (new RegExp(`^/v1/lifecycle/cases/${ID}/documents$`).test(path) && method === "GET") return ["after", "limit"];
  if (new RegExp(`^/v1/lifecycle/documents/${ID}$`).test(path) && method === "GET") return ["revision"];
  if (new RegExp(`^/v1/lifecycle/documents/${ID}/retention-plan$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/lifecycle/documents/${ID}/retire$`).test(path) && method === "POST") return [];
  if (new RegExp(`^/v1/lifecycle/document-operations/${ID}$`).test(path) && method === "GET") return ["request_sha256"];
  if (new RegExp(`^/v1/lifecycle/cases/${ID}/reports$`).test(path) && method === "GET") return ["after", "limit"];
  if (new RegExp(`^/v1/lifecycle/reports/${ID}/retention-plan$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/lifecycle/reports/${ID}/retire$`).test(path) && method === "POST") return [];
  if (new RegExp(`^/v1/lifecycle/report-operations/${ID}$`).test(path) && method === "GET") return ["request_sha256"];
  if (/^\/v1\/lifecycle\/report-removals\/[a-f0-9]{64}$/.test(path) && method === "GET") return [];
  if (/^\/v1\/lifecycle\/report-removals\/[a-f0-9]{64}\/resume$/.test(path) && method === "POST") return [];
  if (typeof path === "string" && (path.startsWith("/v1/private-list") || /^\/v1\/workflows\/[^/]+\/private-lists$/.test(path))) return privateListPolicy(path, method);
  if (path === "/v1/review-queue" && method === "GET") return ["query", "kind", "assignment", "owner", "review_state", "overdue", "freshness", "acknowledged", "limit", "cursor"];
  if (new RegExp(`^/v1/review-queue/${ID}/acknowledge$`).test(path) && method === "POST") return [];
  if (new RegExp(`^/v1/workflows/${ID}/directory$`).test(path) && method === "POST") return [];
  if (["/v1/webhooks", "/v1/webhooks/deliveries"].includes(path) && method === "GET") return ["after", "limit"];
  if (new RegExp(`^/v1/webhooks/changes/${ID}/deliveries$`).test(path) && method === "GET") return ["after", "limit"];
  if (path === "/v1/webhooks" && method === "POST") return [];
  if (path === "/v1/webhooks/config" && method === "GET") return [];
  if (new RegExp(`^/v1/webhooks/(?:operations|subscriptions|deliveries)/${ID}(?:/attempts)?$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/webhooks/(?:subscriptions/${ID}/revoke|deliveries/${ID}/redrive)$`).test(path) && method === "POST") return [];
  if (path === "/v1/service-accounts") return method === "GET" ? ["limit", "offset"] : method === "POST" ? [] : null;
  if (new RegExp(`^/v1/(?:service-accounts|service-account-operations)/${ID}$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/service-accounts/${ID}/revoke$`).test(path) && method === "POST") return [];
  if (path === "/v1/identity-mappings") return method === "GET" ? ["subject_case_id", "cursor", "limit"] : method === "POST" ? [] : null;
  if (new RegExp(`^/v1/identity-mappings/${ID}$`).test(path) && method === "GET") return ["revision"];
  if (new RegExp(`^/v1/identity-mappings/${ID}/history$`).test(path) && method === "GET") return ["before", "limit"];
  if (new RegExp(`^/v1/identity-mappings/${ID}/conflicts$`).test(path) && method === "GET") return ["cursor", "limit"];
  if (new RegExp(`^/v1/identity-mappings/${ID}/(?:observations|review)$`).test(path) && method === "POST") return [];
  if (new RegExp(`^/v1/identity-mapping-operations/${ID}$`).test(path) && method === "GET") return ["request_sha256"];
  if (path === "/v1/feedback") return method === "GET" ? ["case_id", "cursor", "limit"] : method === "POST" ? [] : null;
  if (new RegExp(`^/v1/feedback/${ID}$`).test(path) && method === "GET") return ["revision"];
  if (new RegExp(`^/v1/feedback/${ID}/history$`).test(path) && method === "GET") return ["before", "limit"];
  if (new RegExp(`^/v1/feedback/${ID}/triage$`).test(path) && method === "POST") return [];
  if (new RegExp(`^/v1/feedback-operations/${ID}$`).test(path) && method === "GET") return ["request_sha256"];
  if (path === "/v1/policies" && method === "GET") return ["published_only", "cursor", "limit"];
  if (["/v1/policies", "/v1/policies/test"].includes(path) && method === "POST") return [];
  if (new RegExp(`^/v1/policies/${ID}$`).test(path) && method === "GET") return ["revision", "published_only"];
  if (new RegExp(`^/v1/policies/${ID}/history$`).test(path) && method === "GET") return ["before", "limit", "published_only"];
  if (new RegExp(`^/v1/policies/${ID}/(?:draft|publish)$`).test(path) && method === "POST") return [];
  if (new RegExp(`^/v1/policy-operations/${ID}$`).test(path) && method === "GET") return ["request_sha256"];
  if (new RegExp(`^/v1/lifecycle/cases/${ID}$`).test(path) && ["GET", "POST"].includes(method)) return [];
  if (new RegExp(`^/v1/lifecycle/(?:shares|operations)/${ID}$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/lifecycle/cases/${ID}/retention-plan$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/lifecycle/cases/${ID}/shares$`).test(path)) return method === "GET" ? ["limit", "offset"] : method === "POST" ? [] : null;
  if (new RegExp(`^/v1/lifecycle/(?:cases/${ID}/holds(?:/${ID}/release)?|shares/${ID}/revoke|workspace/offboard)$`).test(path) && method === "POST") return [];
  if (["/v1/shared/exchange", "/v1/shared/close"].includes(path) && method === "POST") return [];
  if (["/v1/shared/session", "/v1/shared/artifacts/pdf", "/v1/shared/artifacts/html"].includes(path) && method === "GET") return [];
  if (new RegExp(`^/v1/repeat-operations/${ID}$`).test(path) && method === "GET") return ["request_sha256"];
  if (path === "/v1/changes" && method === "GET") return ["cursor", "limit", "state", "owner", "case_id"];
  if (new RegExp(`^/v1/changes/${ID}/history$`).test(path) && method === "GET") return ["cursor", "limit"];
  if (new RegExp(`^/v1/changes/${ID}/history/[1-9][0-9]*$`).test(path) && method === "GET") return [];
  if (["/v1/portfolios", "/v1/batches", "/v1/watches", "/v1/usage"].includes(path) && method === "GET") return path === "/v1/watches" ? ["cursor", "limit", "due_only"] : ["cursor", "limit"];
  if (["/v1/portfolios", "/v1/batches", "/v1/batches/preview", "/v1/batches/import/preview", "/v1/watches"].includes(path) && method === "POST") return [];
  if (new RegExp(`^/v1/(?:portfolios|watches|changes)/${ID}$`).test(path) && ["GET", "POST"].includes(method)) return [];
  if (new RegExp(`^/v1/batches/${ID}$`).test(path) && method === "GET") return [];
  // Audited per-row result export of one exact batch version (CSV or JSON attachment).
  if (new RegExp(`^/v1/batches/${ID}/export$`).test(path) && method === "GET") return ["version", "format"];
  if (new RegExp(`^/v1/portfolios/${ID}/watches$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/(?:batches/${ID}/(?:cancel|resume|execute)|watches/${ID}/execute)$`).test(path) && method === "POST") return [];
  if (path === "/v1/billing/status" && method === "GET") return [];
  if (["/v1/billing/checkout", "/v1/billing/portal"].includes(path) && method === "POST") return [];
  if (["/v1/auth/plan", "/v1/auth/config", "/v1/auth/session"].includes(path) && method === "GET") return [];
  if (path === "/v1/auth/callback" && method === "GET") return ["code", "state", "error", "error_description", "iss", "scope", "authuser", "prompt", "hd"];
  if (["/v1/auth/login", "/v1/auth/logout"].includes(path) && method === "POST") return [];
  if (["/v1/identity/invites", "/v1/identity/members"].includes(path) && method === "GET") return ["limit", "offset"];
  if (["/v1/identity/invites", "/v1/identity/organizations"].includes(path) && method === "POST") return [];
  if (new RegExp(`^/v1/identity/(?:invites/${ID}/revoke|members/${ID})$`).test(path) && method === "POST") return [];
  if (["/v1/published-consumer-briefs", "/v1/published-consumer-briefs/catalog", "/v1/published-consumer-briefs/preview", "/v1/consumer-briefs", "/v1/consumer-briefs/preview", "/v1/geo-briefs", "/v1/geo-briefs/preview", "/v1/territory-briefs", "/v1/territory-briefs/preview"].includes(path) && method === "POST") return [];
  if (new RegExp(`^/v1/workflows/${ID}/(?:scenario|scenario-preview|scenario-comparison)$`).test(path) && method === "POST") return [];
  if (["/v1/scenarios", "/v1/scenarios/evaluate"].includes(path) && method === "POST") return [];
  if (path === "/v1/unfinished-work" && method === "GET") return ["kind", "limit", "cursor"];
  if (new RegExp(`^/v1/watches/${ID}/occurrences/${ID}$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/workflows/${ID}/reports/${ID}$`).test(path) && method === "GET") return [];
  if (path === "/v1/workflows") return method === "GET" ? ["query", "kind", "limit", "cursor", "candidate_id"] : method === "POST" ? [] : null;
  if (path === "/v1/workspace/members" && method === "GET") return [];
  if (new RegExp(`^/v1/workflow-operations/${ID}$`).test(path) && method === "GET") return ["request_sha256"];
  if (new RegExp(`^/v1/workflows/${ID}$`).test(path)) return method === "GET" ? ["revision"] : method === "POST" ? [] : null;
  if (new RegExp(`^/v1/workflows/${ID}/history$`).test(path) && method === "GET") return ["limit", "cursor"];
  if (new RegExp(`^/v1/workflows/${ID}/(?:screening|policy)$`).test(path) && method === "POST") return [];
  if (new RegExp(`^/v1/screening-operations/${UUID}$`).test(path) && method === "GET") return ["request_sha256"];
  if (new RegExp(`^/v1/screening-operations/${UUID}/reconcile$`).test(path) && method === "POST") return [];
  if (new RegExp(`^/v1/workflows/${ID}/readiness$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/workflows/${ID}/relationships$`).test(path)) return method === "GET" ? ["revision"] : method === "POST" ? [] : null;
  if (new RegExp(`^/v1/workflows/${ID}/relationships/${ID}/(?:review|withdraw)$`).test(path) && method === "POST") return [];
  if (new RegExp(`^/v1/workflows/${ID}/commercial-assessments$`).test(path)) return method === "GET" ? ["revision"] : method === "POST" ? [] : null;
  if (new RegExp(`^/v1/workflows/${ID}/source-impact$`).test(path) && method === "GET") return ["revision"];
  if (new RegExp(`^/v1/workflows/${ID}/reports$`).test(path) && ["GET", "POST"].includes(method)) return [];
  if (new RegExp(`^/v1/workflows/${ID}/reports/${ID}/execute$`).test(path) && method === "POST") return [];
  if (new RegExp(`^/v1/workflows/${ID}/reports/${ID}/view$`).test(path) && method === "GET") return ["version"];
  if (new RegExp(`^/v1/workflows/${ID}/reports/${ID}/(?:redaction-preview|derivatives)$`).test(path) && method === "POST") return [];
  if (new RegExp(`^/v1/report-derivatives/${ID}$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/report-derivative-operations/${UUID}$`).test(path) && method === "GET") return ["request_sha256"];
  if (new RegExp(`^/v1/reports/${ID}(?:/artifacts/(?:pdf|html|input_json|evidence_json))?$`).test(path) && method === "GET") return [];
  // Customer documents, extraction review, declared ownership and KYB requests.
  if (path === "/v1/documents/config" && method === "GET") return [];
  if (path === "/v1/documents") return method === "GET" ? ["case_id", "cursor", "limit"] : method === "POST" ? [] : null;
  if (new RegExp(`^/v1/documents/${ID}$`).test(path) && method === "GET") return ["revision"];
  if (new RegExp(`^/v1/documents/${ID}/history$`).test(path) && method === "GET") return ["before", "limit"];
  if (new RegExp(`^/v1/documents/${ID}/pages/[1-9][0-9]{0,2}$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/documents/${ID}/content$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/documents/${ID}/(?:rescan|delete)$`).test(path) && method === "POST") return [];
  if (new RegExp(`^/v1/document-operations/${ID}$`).test(path) && method === "GET") return ["request_sha256"];
  if (path === "/v1/extractions") return method === "GET" ? ["case_id", "document_id", "cursor", "limit"] : method === "POST" ? [] : null;
  if (new RegExp(`^/v1/extractions/${ID}/history$`).test(path) && method === "GET") return ["before", "limit"];
  if (new RegExp(`^/v1/extractions/${ID}$`).test(path) && method === "GET") return ["revision"];
  if (new RegExp(`^/v1/extractions/${ID}/(?:review|correct)$`).test(path) && method === "POST") return [];
  if (path === "/v1/ownership") return method === "GET" ? ["case_id", "cursor", "limit"] : method === "POST" ? [] : null;
  if (path === "/v1/ownership/validate" && method === "POST") return [];
  if (new RegExp(`^/v1/ownership/${ID}$`).test(path) && method === "GET") return ["revision"];
  if (new RegExp(`^/v1/ownership/${ID}/history$`).test(path) && method === "GET") return ["before", "limit"];
  if (new RegExp(`^/v1/ownership/${ID}/(?:revise|review)$`).test(path) && method === "POST") return [];
  if (path === "/v1/kyb/templates") return method === "GET" ? ["published_only", "cursor", "limit"] : method === "POST" ? [] : null;
  if (path === "/v1/kyb/templates/preview" && method === "POST") return [];
  if (new RegExp(`^/v1/kyb/templates/${ID}$`).test(path) && method === "GET") return ["revision", "published_only"];
  if (new RegExp(`^/v1/kyb/templates/${ID}/history$`).test(path) && method === "GET") return ["before", "limit"];
  if (new RegExp(`^/v1/kyb/templates/${ID}/(?:draft|publish)$`).test(path) && method === "POST") return [];
  if (path === "/v1/kyb/requests") return method === "GET" ? ["case_id", "cursor", "limit"] : method === "POST" ? [] : null;
  if (new RegExp(`^/v1/kyb/requests/${ID}$`).test(path) && method === "GET") return ["revision"];
  if (new RegExp(`^/v1/kyb/requests/${ID}/submission$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/kyb/requests/${ID}/revoke$`).test(path) && method === "POST") return [];
  if (path === "/v1/me" && method === "GET") return [];
  if (path === "/v1/cases" && method === "GET") return ["query", "limit", "cursor", "statuses"];
  if (path === "/v1/cases" && method === "POST") return [];
  if (path === "/v1/cases/from-opportunity") return method === "POST" ? [] : null;
  if (new RegExp(`^/v1/case-operations/${ID}$`).test(path) && method === "GET") return ["request_sha256"];
  if (new RegExp(`^/v1/cases/${ID}/opportunity$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/cases/${ID}$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/cases/${ID}/notes$`).test(path) && method === "POST") return [];
  // Durable investigations: exact routes, methods and closed query parameters.
  if (path === "/v1/investigation-capabilities" && method === "GET") return [];
  if (path === "/v1/investigations/preview" && method === "POST") return [];
  if (path === "/v1/investigations") return method === "GET" ? ["cursor", "limit"] : method === "POST" ? [] : null;
  if (new RegExp(`^/v1/investigations/${ID}$`).test(path) && method === "GET") return ["version"];
  if (new RegExp(`^/v1/investigations/${ID}/(?:plans|runs)$`).test(path) && method === "POST") return [];
  if (new RegExp(`^/v1/investigation-runs/${ID}(?:/(?:summary|attachments))?$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/investigation-runs/${ID}/observations$`).test(path) && method === "GET") return ["step_id", "cursor", "limit"];
  if (new RegExp(`^/v1/investigation-runs/${ID}/(?:cancel|resume|execute|attachments)$`).test(path) && method === "POST") return [];
  if (new RegExp(`^/v1/investigation-operations/${ID}$`).test(path) && method === "GET") return ["request_sha256"];
  if (["/v1/case-assignments", "/v1/case-assignments/preview"].includes(path) && method === "POST") return [];
  if (new RegExp(`^/v1/case-assignment-operations/${ID}$`).test(path) && method === "GET") return ["request_sha256"];
  // Workspace productivity: typed search, the case library and actor-private drafts.
  if (path === "/v1/search" && method === "GET") return ["query"];
  if (path === "/v1/case-library" && method === "GET") return ["query", "kind", "owner", "assignee", "reviewer", "review", "disposition", "freshness", "updated_from", "updated_to", "limit", "cursor"];
  if (path === "/v1/drafts" && method === "GET") return ["limit", "cursor"];
  if (/^\/v1\/drafts\/draft-[a-f0-9]{40}$/.test(path) && ["GET", "POST"].includes(method)) return [];
  if (/^\/v1\/drafts\/draft-[a-f0-9]{40}\/discard$/.test(path) && method === "POST") return [];
  if (new RegExp(`^/v1/draft-operations/${ID}$`).test(path) && method === "GET") return ["request_sha256"];
  // Usage and budgets, support and service status, source operations (p05_0026-0027).
  if (path === "/v1/usage/summary" && method === "GET") return ["period"];
  if (path === "/v1/usage/attempts" && method === "GET") return ["period", "outcome", "cursor", "limit"];
  if (path === "/v1/usage/admission" && method === "GET") return ["units"];
  if (path === "/v1/usage/budgets") return method === "GET" ? ["cursor", "limit"] : method === "POST" ? [] : null;
  if (new RegExp(`^/v1/usage/budgets/${ID}/history$`).test(path) && method === "GET") return ["before", "limit"];
  if (new RegExp(`^/v1/(?:usage|support)-operations/${ID}$`).test(path) && method === "GET") return ["request_sha256"];
  if (path === "/v1/support/status" && method === "GET") return [];
  if (path === "/v1/support/failures" && method === "GET") return ["cursor", "limit"];
  if (path === "/v1/support/affected-work" && method === "GET") return ["capability_id", "kind", "cursor", "limit"];
  if (path === "/v1/support/requests") return method === "GET" ? ["cursor", "limit"] : method === "POST" ? [] : null;
  if (new RegExp(`^/v1/support/requests/${ID}$`).test(path) && method === "GET") return ["revision"];
  if (new RegExp(`^/v1/support/requests/${ID}/history$`).test(path) && method === "GET") return ["before", "limit"];
  if (new RegExp(`^/v1/support/requests/${ID}/(?:respond|inform)$`).test(path) && method === "POST") return [];
  if (path === "/v1/source-generations" && method === "GET") return ["before", "limit"];
  if (["/v1/source-generations/stage-retained", "/v1/source-generations/promotions"].includes(path) && method === "POST") return [];
  if (/^\/v1\/source-generations\/generation-[a-f0-9]{64}\/preview$/.test(path) && method === "GET") return ["action"];
  if (new RegExp(`^/v1/source-generation-operations/${ID}$`).test(path) && method === "GET") return ["request_sha256"];
  if (new RegExp(`^/v1/source-generation-operations/${ID}/reconcile$`).test(path) && method === "POST") return [];
  if (path === "/v1/source-operations/capabilities" && method === "GET") return [];
  if (path === "/v1/source-operations/company-directory/schema-probes" && method === "POST") return [];
  if (/^\/v1\/source-operations\/company-directory\/schema-probes\/[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/.test(path) && method === "GET") return [];
  if (/^\/v1\/source-operations\/company-directory\/schema-probes\/[A-Za-z0-9][A-Za-z0-9._:-]{0,159}\/reconcile$/.test(path) && method === "POST") return [];
  if (/^\/v1\/source-operations\/capabilities\/(?:[a-z_]{3,40}|geo:[a-z][a-z0-9-]{2,63})$/.test(path) && method === "GET") return [];
  if (/^\/v1\/source-operations\/capabilities\/(?:[a-z_]{3,40}|geo:[a-z][a-z0-9-]{2,63})\/decisions$/.test(path)) return method === "GET" ? ["before", "limit"] : method === "POST" ? [] : null;
  if (path === "/v1/source-operations/meaning" && method === "GET") return [];
  if (path === "/v1/source-operations/meaning/contract" && method === "GET") return ["mapping_id"];
  if (path === "/v1/source-operations/meaning/decisions" && method === "POST") return [];
  if (new RegExp(`^/v1/source-operation-receipts/${ID}$`).test(path) && method === "GET") return ["request_sha256"];
  return null;
}
function send(response, status, data, request = null) {
  response.statusCode = status;
  response.setHeader("Cache-Control", "no-store, private");
  response.setHeader("Content-Type", "application/json; charset=utf-8");
  response.setHeader("X-Content-Type-Options", "nosniff");
  const encoded = encodeBody(request, Buffer.from(JSON.stringify(data)));
  if (encoded.encoding) {
    response.setHeader("Content-Encoding", encoded.encoding);
    response.setHeader("Vary", "Accept-Encoding");
  }
  response.setHeader("Content-Length", encoded.body.byteLength);
  response.end(encoded.body);
}
function error(response, status, code) { send(response, status, { error: { code, safe_message: code } }); }
async function boundedBody(stream, limit) {
  const chunks = []; let length = 0;
  for await (const chunk of stream) {
    const bytes = Buffer.from(chunk); length += bytes.length;
    if (length > limit) throw new Error("BODY_BOUND");
    chunks.push(bytes);
  }
  return Buffer.concat(chunks);
}
async function handler(request, response) {
  response.setHeader("Referrer-Policy", "no-referrer");
  const url = new URL(request.url, "http://private-proxy.invalid");
  const path = url.searchParams.get("path"), method = request.method;
  const allowed = policy(path, method);
  if (allowed === null || url.searchParams.getAll("path").length !== 1) return error(response, 403, "PRIVATE_ROUTE_DENIED");
  for (const key of url.searchParams.keys()) {
    if (key !== "path" && !allowed.includes(key)) return error(response, 400, "PRIVATE_QUERY_DENIED");
    // Case status is an existing repeated-list parameter. New operation/snapshot
    // reads accept exactly one value and never choose between ambiguous digests.
    if (!(path === "/v1/cases" && key === "statuses") && url.searchParams.getAll(key).length !== 1) return error(response, 400, "PRIVATE_QUERY_DENIED");
  }
  const authRoute = path.startsWith("/v1/auth/");
  const sharedRoute = path.startsWith("/v1/shared/");
  const callback = path === "/v1/auth/callback";
  const origin = request.headers.origin;
  if (origin) {
    try { if (new URL(origin).host !== request.headers.host) return error(response, 403, "PRIVATE_ORIGIN_DENIED"); }
    catch { return error(response, 403, "PRIVATE_ORIGIN_DENIED"); }
  }
  if (!callback && request.headers["sec-fetch-site"] === "cross-site") return error(response, 403, "PRIVATE_ORIGIN_DENIED");
  const authorization = request.headers.authorization;
  if (authorization !== undefined && (typeof authorization !== "string" || !/^Bearer [A-Za-z0-9._~-]{16,4096}$/.test(authorization))) return error(response, 401, "PRIVATE_BEARER_REQUIRED");
  const cookies = String(request.headers.cookie || "").split(";").map(value => value.trim()).filter(value => sharedRoute ? /^__Host-cpdi-share=[A-Za-z0-9_-]{1,128}$/.test(value) : /^__Host-cpdi-session=[A-Za-z0-9_-]{1,128}$/.test(value) || /^__Host-cpdi-oauth=[A-Za-z0-9+/=._~-]{1,4096}$/.test(value)).join("; ");
  if (!authorization && !cookies && !authRoute && !sharedRoute) return error(response, 401, "PRIVATE_BEARER_REQUIRED");
  const headers = { Accept: "application/json", "X-Purpose-Code": "organization_due_diligence", ...forwardingHeaders(request) };
  if (authorization && !authRoute && !sharedRoute) headers.Authorization = authorization;
  else {
    if (cookies) headers.Cookie = cookies;
    if (origin) headers.Origin = origin;
    const csrf = request.headers["x-csrf-token"];
    if (typeof csrf === "string" && /^[A-Za-z0-9_-]{16,256}$/.test(csrf)) headers["X-CSRF-Token"] = csrf;
    if (method === "POST" && (!origin || (!sharedRoute && !["/v1/auth/login", "/v1/auth/logout"].includes(path) && !headers["X-CSRF-Token"]))) return error(response, 403, "PRIVATE_CSRF_REQUIRED");
  }
  if (path.startsWith("/v1/workflows") || path.startsWith("/v1/workflow-operations")) headers["X-Purpose-Code"] = "private_workflow";
  if (path === "/v1/cases/from-opportunity" || path.startsWith("/v1/case-operations/") || path.endsWith("/opportunity")) headers["X-Purpose-Code"] = "public_procurement_research";
  if (/^\/v1\/investigation(?:s|-runs|-operations|-capabilities)(?:\/|$)/.test(path)) headers["X-Purpose-Code"] = "private_investigation";
  let body;
  const upload = method === "POST" && path === UPLOAD_PATH && MULTIPART.test(request.headers["content-type"] || "");
  if (upload) {
    const idempotency = request.headers["idempotency-key"];
    if (typeof idempotency !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/.test(idempotency)) return error(response, 400, "IDEMPOTENCY_KEY_REQUIRED");
    headers["Content-Type"] = request.headers["content-type"];
    headers["Idempotency-Key"] = idempotency;
    try {
      body = request.body === undefined ? await boundedBody(request, MAX_UPLOAD) : Buffer.from(request.body);
      if (body.length > MAX_UPLOAD) return error(response, 413, "PRIVATE_BODY_BOUND");
    } catch (failure) { return error(response, failure.message === "BODY_BOUND" ? 413 : 400, failure.message === "BODY_BOUND" ? "PRIVATE_BODY_BOUND" : "PRIVATE_BODY_INVALID"); }
  } else if (method === "POST") {
    const idempotency = request.headers["idempotency-key"];
    if (!authRoute && !sharedRoute && (typeof idempotency !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/.test(idempotency))) return error(response, 400, "IDEMPOTENCY_KEY_REQUIRED");
    if (!(request.headers["content-type"] || "").toLowerCase().startsWith("application/json")) return error(response, 415, "PRIVATE_JSON_REQUIRED");
    headers["Content-Type"] = "application/json";
    if (idempotency) headers["Idempotency-Key"] = idempotency;
    try {
      body = request.body === undefined ? await boundedBody(request, bodyLimit(path)) : Buffer.from(typeof request.body === "string" ? request.body : JSON.stringify(request.body));
      if (body.length > bodyLimit(path)) return error(response, 413, "PRIVATE_BODY_BOUND");
      JSON.parse(body.toString("utf8"));
    } catch (failure) { return error(response, failure.message === "BODY_BOUND" ? 413 : 400, failure.message === "BODY_BOUND" ? "PRIVATE_BODY_BOUND" : "PRIVATE_BODY_INVALID"); }
  }
  const base = upstreamBase();
  if (!base) return error(response, 503, "PRIVATE_UPSTREAM_UNCONFIGURED");
  const upstream = new URL(path, base);
  for (const [key, value] of url.searchParams) if (key !== "path") upstream.searchParams.append(key, value);
  try {
    // Exactly one attempt. An uncertain write must be reconciled with its same key.
    const result = await fetch(upstream, { method, headers, body, redirect: "manual", cache: "no-store", signal: AbortSignal.timeout(20_000) });
    const setCookies = authRoute || sharedRoute
      ? result.headers.getSetCookie().filter(value => sharedRoute ? /^__Host-cpdi-share=/.test(value) : /^__Host-cpdi-(?:session|oauth)=/.test(value))
      : [];
    const publicOrigin = process.env.CPDI_CUSTOMER_PUBLIC_ORIGIN;
    const location = callback ? result.headers.get("location") : null;
    const callbackSucceeded = callback && result.status === 303
      && Boolean(publicOrigin)
      && [`${publicOrigin}/suscripcion`, `${publicOrigin}/cases`].includes(location)
      && setCookies.some(value => /^__Host-cpdi-session=[^;\s]+/.test(value));
    const noOpLogoutOrClose = (path === "/v1/auth/logout" || path === "/v1/shared/close")
      && (!cookies || result.headers.get("x-traza-state-mutated") !== "1");
    if ((method === "POST" && path !== "/v1/auth/login" && !noOpLogoutOrClose && result.ok) || callbackSucceeded) await require("./checkpoint.js")();
    if (result.status === 429 && retryAfter(result.headers)) response.setHeader("Retry-After", retryAfter(result.headers));
    if (setCookies.length) response.setHeader("Set-Cookie", setCookies);
    if (callback && result.status === 303) {
      if (!publicOrigin || ![`${publicOrigin}/suscripcion`, `${publicOrigin}/cases`, `${publicOrigin}/cases?login=failed`].includes(location)) return error(response, 502, "PRIVATE_AUTH_REDIRECT_INVALID");
      response.statusCode = 303;
      response.setHeader("Cache-Control", "no-store, private");
      response.setHeader("Location", location.slice(publicOrigin.length));
      response.end(); return;
    }
    if (result.ok && (/^\/v1\/reports\/[^/]+\/artifacts\//.test(path) || /^\/v1\/shared\/artifacts\//.test(path))) {
      const kind = path.split("/").at(-1);
      const types = { pdf: "application/pdf", html: "text/html", input_json: "application/json", evidence_json: "application/json" };
      if (!result.headers.get("content-type")?.startsWith(types[kind])) return error(response, 502, "PRIVATE_ARTIFACT_INVALID");
      const bytes = await boundedBody(result.body, kind === "pdf" ? 25_000_000 : MAX_RESPONSE);
      if (kind === "pdf" && !bytes.subarray(0, 5).equals(Buffer.from("%PDF-"))) return error(response, 502, "PRIVATE_ARTIFACT_INVALID");
      response.statusCode = 200;
      response.setHeader("Cache-Control", "no-store, private");
      response.setHeader("Content-Type", types[kind]);
      response.setHeader("X-Content-Type-Options", "nosniff");
      response.setHeader("Content-Security-Policy", "sandbox; default-src 'none'; style-src 'unsafe-inline'");
      response.setHeader("Content-Disposition", `attachment; filename="${path.split("/")[3]}-${kind}.${kind.endsWith("json") ? "json" : kind}"`);
      if (result.headers.get("etag")) response.setHeader("ETag", result.headers.get("etag"));
      response.end(bytes); return;
    }
    const batchExport = new RegExp(`^/v1/batches/(${ID})/export$`).exec(path);
    if (result.ok && batchExport) {
      // The requested format fixes the only acceptable type; names never come from upstream.
      const format = url.searchParams.get("format"), version = url.searchParams.get("version") || "";
      const types = { csv: "text/csv", json: "application/json" };
      const type = (result.headers.get("content-type") || "").split(";", 1)[0].trim();
      if (!Object.hasOwn(types, format) || type !== types[format] || !/^[1-9][0-9]{0,9}$/.test(version)) return error(response, 502, "PRIVATE_EXPORT_INVALID");
      const bytes = await boundedBody(result.body, MAX_RESPONSE);
      response.statusCode = 200;
      response.setHeader("Cache-Control", "no-store, private");
      response.setHeader("Content-Type", format === "csv" ? "text/csv; charset=utf-8" : "application/json");
      response.setHeader("X-Content-Type-Options", "nosniff");
      response.setHeader("Content-Security-Policy", "sandbox; default-src 'none'");
      response.setHeader("Content-Disposition", `attachment; filename="lote-${batchExport[1].toLowerCase().replace(/[^a-z0-9-]/g, "-").slice(0, 120)}-v${version}.${format}"`);
      if (result.headers.get("etag")) response.setHeader("ETag", result.headers.get("etag"));
      response.end(bytes); return;
    }
    if (result.ok && /^\/v1\/documents\/[^/]+\/content$/.test(path)) {
      // Only scanner-clean bytes reach here; the type is re-proven before download.
      const magic = { "application/pdf": Buffer.from("%PDF-"), "image/png": Buffer.from([0x89, 0x50, 0x4e, 0x47]), "image/jpeg": Buffer.from([0xff, 0xd8, 0xff]) };
      const type = (result.headers.get("content-type") || "").split(";", 1)[0];
      if (!magic[type]) return error(response, 502, "PRIVATE_DOCUMENT_INVALID");
      const bytes = await boundedBody(result.body, MAX_UPLOAD);
      if (!bytes.subarray(0, magic[type].length).equals(magic[type])) return error(response, 502, "PRIVATE_DOCUMENT_INVALID");
      response.statusCode = 200;
      response.setHeader("Cache-Control", "no-store, private");
      response.setHeader("Content-Type", type);
      response.setHeader("X-Content-Type-Options", "nosniff");
      response.setHeader("Content-Security-Policy", "sandbox; default-src 'none'");
      response.setHeader("Content-Disposition", `attachment; filename="documento-${path.split("/")[3]}.${{ "application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg" }[type]}"`);
      if (result.headers.get("etag")) response.setHeader("ETag", result.headers.get("etag"));
      response.end(bytes); return;
    }
    if (!result.headers.get("content-type")?.includes("application/json")) return error(response, 502, "PRIVATE_RESPONSE_INVALID");
    const payload = JSON.parse((await boundedBody(result.body, MAX_RESPONSE)).toString("utf8"));
    send(response, result.status, payload, request);
  } catch { error(response, 503, method === "POST" ? "PRIVATE_WRITE_OUTCOME_UNKNOWN" : "PRIVATE_UPSTREAM_UNAVAILABLE"); }
}
module.exports = handler;
module.exports.policy = policy;

// Polar signs the raw bytes. Keep this path independent of browser credentials.
module.exports.polarWebhook = async function polarWebhook(request, response) {
  if (request.method !== "POST") return error(response, 405, "POST_REQUIRED");
  const base = upstreamBase();
  if (!base) return error(response, 503, "PRIVATE_UPSTREAM_UNCONFIGURED");
  const headers = { "Content-Type": "application/json" };
  const localCLI = process.env.TRAZA_LOOPBACK_ONLY === "true"
    && process.env.TRAZA_POLAR_ENVIRONMENT === "sandbox"
    && process.env.TRAZA_POLAR_CLI === "1";
  for (const name of ["webhook-id", "webhook-signature", "webhook-timestamp", "webhook-api-version"]) {
    const value = request.headers[name];
    // Forward the original signed request. The API independently checks the version.
    if (localCLI && name === "webhook-api-version" && value === undefined) continue;
    if (typeof value !== "string" || value.length > 1024) return error(response, 400, "POLAR_HEADER_REQUIRED");
    headers[name] = value;
  }
  try {
    const body = await boundedBody(request, 1_000_000);
    const result = await fetch(new URL("/v1/billing/webhook", base), {method:"POST", headers, body, redirect:"error", signal:AbortSignal.timeout(10_000)});
    await result.body?.cancel();
    send(response, result.status, { received: result.ok });
  } catch (failure) { error(response, failure.message === "BODY_BOUND" ? 413 : 503, "POLAR_DELIVERY_FAILED"); }
};
