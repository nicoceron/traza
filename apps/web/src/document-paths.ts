// Exact private routes and query keys for documents, extraction review, ownership and KYB.
const ID = "[A-Za-z0-9][A-Za-z0-9._:-]{0,159}";
const routes: [RegExp, readonly string[]][] = [
  [new RegExp(`^/v1/lifecycle/cases/${ID}/documents$`), ["after", "limit"]],
  [new RegExp(`^/v1/lifecycle/documents/${ID}$`), ["revision"]],
  [new RegExp(`^/v1/lifecycle/documents/${ID}/(?:retention-plan|retire)$`), []],
  [new RegExp(`^/v1/lifecycle/document-operations/${ID}$`), ["request_sha256"]],
  [/^\/v1\/documents\/config$/, []],
  [/^\/v1\/documents$/, ["case_id", "cursor", "limit"]],
  [new RegExp(`^/v1/documents/${ID}$`), ["revision"]],
  [new RegExp(`^/v1/documents/${ID}/history$`), ["before", "limit"]],
  [new RegExp(`^/v1/documents/${ID}/pages/[1-9][0-9]{0,2}$`), []],
  [new RegExp(`^/v1/documents/${ID}/(?:rescan|delete)$`), []],
  [new RegExp(`^/v1/document-operations/${ID}$`), ["request_sha256"]],
  [/^\/v1\/extractions$/, ["case_id", "document_id", "cursor", "limit"]],
  [new RegExp(`^/v1/extractions/${ID}$`), ["revision"]],
  [new RegExp(`^/v1/extractions/${ID}/(?:review|correct)$`), []],
  [new RegExp(`^/v1/extractions/${ID}/history$`), ["before", "limit"]],
  [/^\/v1\/ownership$/, ["case_id", "cursor", "limit"]],
  [/^\/v1\/ownership\/validate$/, []],
  [new RegExp(`^/v1/ownership/${ID}$`), ["revision"]],
  [new RegExp(`^/v1/ownership/${ID}/history$`), ["before", "limit"]],
  [new RegExp(`^/v1/ownership/${ID}/(?:revise|review)$`), []],
  [/^\/v1\/kyb\/templates$/, ["published_only", "cursor", "limit"]],
  [/^\/v1\/kyb\/templates\/preview$/, []],
  [new RegExp(`^/v1/kyb/templates/${ID}$`), ["revision", "published_only"]],
  [new RegExp(`^/v1/kyb/templates/${ID}/history$`), ["before", "limit"]],
  [new RegExp(`^/v1/kyb/templates/${ID}/(?:draft|publish)$`), []],
  [/^\/v1\/kyb\/requests$/, ["case_id", "cursor", "limit"]],
  [new RegExp(`^/v1/kyb/requests/${ID}$`), ["revision"]],
  [new RegExp(`^/v1/kyb/requests/${ID}/(?:submission|revoke)$`), []],
];
export function documentRoute(pathname: string): readonly string[] | null {
  return routes.find(([pattern]) => pattern.test(pathname))?.[1] ?? null;
}
