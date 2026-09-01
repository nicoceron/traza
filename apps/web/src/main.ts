import { CpdiApiError, CpdiTransportError, MemoryBearerToken, PublicApiClient } from "../../web-contract/client/index.js";
import type { RequestOptions } from "../../web-contract/client/types.js";
import type {
  Anomaly, AssetDetail, CaseDetail, CaseSummary, CatalogItem, CatalogResult, CoverageResult,
  EntityDetail, EntitySummary, EvidenceRef, GeographyProfile, GeographyUnit, HealthReady,
  MetricDefinition, MetricResult, Page, Relationship, ReportState, Revision,
} from "./models.js";
import { errorKind, formatNumber, humanizeStatus, metricDomain, statusFromRows } from "./ui-model.js";
import { createPilotFetch } from "./public-proxy.js";

type AnyRecord = Record<string, unknown>;
type View = "overview" | "catalog" | "territorial" | "counterparty" | "market" | "cases" | "reports";

const tokenStore = new MemoryBearerToken();
let api: PublicApiClient | null = null;
let activeView: View = "overview";
let catalogCursor: string | null = null;
let selectedCatalogId: string | null = null;
let selectedGeography: GeographyUnit | null = null;
let selectedEntity: EntitySummary | null = null;
let selectedCase: CaseSummary | null = null;
let metrics: MetricDefinition[] = [];
let reportPollTimer: number | null = null;

const app = document.querySelector<HTMLDivElement>("#app");
if (!app) throw new Error("APP_ROOT_MISSING");
const appRoot = app;

const runtime = (await import("./config.js")).runtimeConfig;

function el<K extends keyof HTMLElementTagNameMap>(tag: K, className?: string, text?: string): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function clear(node: Element): void { while (node.firstChild) node.removeChild(node.firstChild); }

function button(text: string, onClick: () => void, className = "button button-secondary"): HTMLButtonElement {
  const node = el("button", className, text);
  node.type = "button";
  node.addEventListener("click", onClick);
  return node;
}

function submitButton(text: string, className = "button button-primary"): HTMLButtonElement {
  const node = el("button", className, text);
  node.type = "submit";
  return node;
}

function formRow(onSubmit: () => void): HTMLFormElement {
  const form = el("form", "form-row");
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    onSubmit();
  });
  return form;
}

function field(label: string, type = "text", value = "", placeholder = ""): HTMLInputElement {
  const wrap = el("label", "field");
  wrap.append(el("span", "field-label", label));
  const input = el("input") as HTMLInputElement;
  input.type = type;
  input.value = value;
  input.placeholder = placeholder;
  wrap.append(input);
  return input;
}

function selectField(label: string, options: Array<{ value: string; label: string }>): HTMLSelectElement {
  const wrap = el("label", "field");
  wrap.append(el("span", "field-label", label));
  const select = el("select") as HTMLSelectElement;
  for (const option of options) select.append(new Option(option.label, option.value));
  wrap.append(select);
  return select;
}

function panel(title: string, subtitle?: string, className = "panel"): HTMLElement {
  const node = el("section", className);
  const heading = el("div", "panel-heading");
  const copy = el("div");
  copy.append(el("h2", "panel-title", title));
  if (subtitle) copy.append(el("p", "panel-subtitle", subtitle));
  heading.append(copy);
  node.append(heading);
  return node;
}

function badge(value: unknown, tone = "neutral"): HTMLElement {
  return el("span", `badge badge-${tone}`, humanizeStatus(value));
}

function emptyState(message: string): HTMLElement {
  const node = el("div", "empty-state", message);
  node.setAttribute("role", "status");
  return node;
}

function skeleton(message = "Loading evidence…"): HTMLElement {
  const node = el("div", "loading", message);
  node.setAttribute("role", "status");
  node.setAttribute("aria-live", "polite");
  return node;
}

function safeLink(parent: HTMLElement, uri: unknown, label: string): void {
  if (typeof uri !== "string" || !uri.startsWith("https://")) return;
  const link = el("a", "evidence-link", label) as HTMLAnchorElement;
  link.href = uri;
  link.target = "_blank";
  link.rel = "noreferrer";
  parent.append(link);
}

function evidenceRail(evidence: EvidenceRef[] | undefined, title = "Evidence & provenance"): HTMLElement {
  const node = panel(title, "Facts remain tied to a source revision or evidence receipt.", "panel evidence-panel");
  const body = el("div", "evidence-list");
  if (!evidence?.length) body.append(emptyState("No evidence receipt returned by the public API."));
  for (const item of evidence ?? []) {
    const row = el("div", "evidence-row");
    const copy = el("div");
    copy.append(el("strong", undefined, item.label || item.evidence_id));
    copy.append(el("small", "muted", `${item.evidence_type} · ${item.access_class}${item.source_revision_id ? ` · revision ${item.source_revision_id}` : ""}`));
    if (item.as_of) copy.append(el("small", "muted", `As of ${item.as_of}`));
    row.append(copy);
    safeLink(row, item.uri, "Open official evidence");
    body.append(row);
  }
  node.append(body);
  return node;
}

function errorPanel(error: unknown, retry?: () => void): HTMLElement {
  const node = el("div", "api-error");
  node.setAttribute("role", "alert");
  let title = "Request failed";
  let detail = "The public API did not return a usable response.";
  let code = "UNKNOWN";
  let trace = "";
  let tone = "danger";
  if (error instanceof CpdiApiError) {
    const kind = errorKind(error.status);
    title = kind === "auth" ? "Authentication required" : kind === "forbidden" ? "Access denied" : kind === "degraded" ? "Service degraded" : "Source or API error";
    detail = kind === "auth" ? "This protected workspace requires an analyst session. The public catalog remains available without a token." : error.envelope?.error.safe_message ?? detail;
    code = error.envelope?.error.code ?? `HTTP_${error.status}`;
    trace = error.traceId ? `Trace ${error.traceId}` : "";
    tone = kind === "degraded" ? "warning" : "danger";
  } else if (error instanceof CpdiTransportError) {
    title = error.code === "API_REQUEST_ABORTED" ? "Request cancelled" : "Network unavailable";
    detail = error.code === "API_REQUEST_ABORTED" ? "The request was cancelled before completion." : "The configured API could not be reached. Check the connection and retry.";
    code = error.code;
    tone = "warning";
  } else if (error instanceof Error) detail = error.message;
  node.append(badge(title, tone), el("strong", "error-title", detail), el("small", "muted", `${code}${trace ? ` · ${trace}` : ""}`));
  if (retry) node.append(button("Retry", retry));
  return node;
}

function requireApi(parent: HTMLElement): PublicApiClient | null {
  if (!api) {
    const warning = el("div", "config-warning");
    warning.append(el("strong", undefined, "API configuration required"), el("span", undefined, "Set NEXT_PUBLIC_CPDI_API_BASE_URL and NEXT_PUBLIC_CPDI_RELEASE_ID at build time, then reload."));
    parent.append(warning);
    return null;
  }
  return api;
}

function requestOptions(purposeCode = "decision_support"): RequestOptions { return { purposeCode }; }

function sourceStatus(status: string): string { return /suppress|redact|confidential/i.test(status) ? "suppressed" : /provisional|preliminary/i.test(status) ? "provisional" : status; }

function metricRows(result: MetricResult): AnyRecord[] {
  return result.rows;
}

function renderShell(): void {
  clear(appRoot);
  const shell = el("div", "shell");
  const skip = el("a", "skip-link", "Skip to main content") as HTMLAnchorElement;
  skip.href = "#main-content";
  appRoot.append(skip);
  const rail = el("aside", "sidebar");
  const brand = el("div", "brand");
  brand.append(el("span", "brand-mark", "C"), el("div", undefined, "CPDI"), el("small", "muted", "Analyst console"));
  rail.append(brand);
  const nav = el("nav", "nav");
  nav.setAttribute("aria-label", "Primary analyst navigation");
  const navItems: Array<[View, string, string]> = [["overview", "01", "Overview"], ["catalog", "02", "Catalog"], ["territorial", "03", "Territorial"], ["counterparty", "04", "Counterparty"], ["market", "05", "Market monitor"], ["cases", "06", "Cases"], ["reports", "07", "Reports"]];
  for (const [view, number, label] of navItems) {
    const item = button(`${number}  ${label}`, () => {
      activeView = view;
      renderShell();
      document.querySelector<HTMLElement>("#main-content")?.focus();
    }, `nav-item${activeView === view ? " nav-item-active" : ""}`);
    if (activeView === view) item.setAttribute("aria-current", "page");
    nav.append(item);
  }
  rail.append(nav);
  const foot = el("div", "sidebar-foot");
  foot.append(badge("evidence-native", "success"), el("small", "muted", "No raw storage access · review gates apply"));
  rail.append(foot);
  shell.append(rail);

  const content = el("main", "main");
  content.id = "main-content";
  content.tabIndex = -1;
  const top = el("header", "topbar");
  const crumb = el("div");
  crumb.append(el("span", "eyebrow", "COLOMBIA PUBLIC DATA INTELLIGENCE"), el("h1", undefined, navItems.find(([view]) => view === activeView)?.[2] ?? "Analyst console"));
  top.append(crumb);
  const session = el("div", "session");
  session.append(el("small", "muted", runtime.releaseId ? `Release ${runtime.releaseId}` : "Release not configured"));
  session.append(badge("public catalog", "success"));
  const operatorSession = el("details", "operator-session");
  operatorSession.append(el("summary", undefined, "Connect protected analyst session"));
  const tokenInput = field("Bearer token", "password", "", "In-memory only");
  tokenInput.classList.add("token-field");
  const tokenAction = el("div", "token-actions");
  tokenAction.append(button("Use token", () => { try { tokenStore.set(tokenInput.value); tokenInput.value = ""; refreshConnection(); } catch { tokenAction.append(el("small", "error-text", "Token must be a compact bearer value.")); } }, "button button-primary"));
  tokenAction.append(button("Clear", () => { tokenStore.clear(); refreshConnection(); }));
  operatorSession.append(tokenInput.parentElement as HTMLElement, tokenAction);
  session.append(operatorSession);
  top.append(session);
  content.append(top);
  const viewRoot = el("div", "view");
  content.append(viewRoot);
  shell.append(content);
  appRoot.append(shell);
  void renderView(viewRoot);
}

function refreshConnection(): void {
  renderShell();
}

async function renderView(root: HTMLElement): Promise<void> {
  const statusLine = el("div", "view-status");
  statusLine.classList.add("connection-status");
  statusLine.setAttribute("aria-live", "polite");
  statusLine.append(badge(tokenStore.get() ? "protected analyst session" : "public catalog session", tokenStore.get() ? "success" : "neutral"));
  root.append(statusLine);
  if (!tokenStore.get() && !["overview", "catalog"].includes(activeView)) {
    const gate = panel("Protected analyst workspace", "Company review, metrics, cases and reports require an authenticated analyst identity.");
    gate.append(el("p", "muted", "This pilot exposes the redacted public catalog without a token. A real user session is not configured yet, and the browser never receives the service credential used by the catalog proxy."));
    root.append(gate);
    return;
  }
  if (activeView === "overview") await renderOverview(root);
  if (activeView === "catalog") await renderCatalog(root);
  if (activeView === "territorial") await renderTerritorial(root);
  if (activeView === "counterparty") await renderCounterparty(root);
  if (activeView === "market") await renderMarket(root);
  if (activeView === "cases") await renderCases(root);
  if (activeView === "reports") await renderReports(root);
}

async function renderOverview(root: HTMLElement): Promise<void> {
  root.append(el("p", "lede", "A decision workspace built from producer-approved views, source revisions, and inspectable evidence—not a claim engine."));
  const grid = el("div", "metric-grid");
  const coveragePanel = panel("Source coverage", "Inventory health across the current release.");
  coveragePanel.append(skeleton());
  const readinessPanel = panel("Release readiness", "Typed service and source status.");
  readinessPanel.append(skeleton());
  const errorsPanel = panel("Current source errors", "Open anomalies and degraded feeds requiring review.");
  errorsPanel.append(skeleton());
  grid.append(coveragePanel, readinessPanel, errorsPanel);
  root.append(grid);
  const client = requireApi(root);
  if (!client) return;
  const [coverage, readiness, anomalies] = await Promise.allSettled([
    client.catalogCoverage<CoverageResult>({}, requestOptions("catalog_review")),
    client.healthReady<HealthReady>(requestOptions("catalog_review")),
    tokenStore.get() ? client.anomalyList<Page<Anomaly>>({ statuses: ["open"], limit: 50 }, requestOptions("catalog_review")) : Promise.resolve<Page<Anomaly> | null>(null),
  ]);
  clear(coveragePanel);
  clear(readinessPanel);
  clear(errorsPanel);
  coveragePanel.append(el("div", "panel-heading", ""));
  if (coverage.status === "fulfilled") {
    const totals = coverage.value.totals;
    const tiles = el("div", "mini-grid");
    for (const [label, value] of [["Discovered", totals.discovered], ["Classified", totals.classified], ["Inaccessible", totals.inaccessible], ["Unresolved", totals.unresolved]] as const) {
      const tile = el("div", "mini-tile"); tile.append(el("strong", undefined, formatNumber(value)), el("small", "muted", label)); tiles.append(tile);
    }
    coveragePanel.append(tiles);
    const note = coverage.value.warnings?.join(" · ");
    if (note) coveragePanel.append(el("p", "warning-text", note));
  } else coveragePanel.append(errorPanel(coverage.reason, () => renderShell()));
  if (readiness.status === "fulfilled") {
    readinessPanel.append(badge(readiness.value.ready ? "ready" : "not ready", readiness.value.ready ? "success" : "warning"));
    for (const item of readiness.value.degraded_features) readinessPanel.append(el("div", "status-row", `Degraded feature · ${item}`));
    if (!readiness.value.degraded_features.length) readinessPanel.append(el("p", "muted", "No degraded features were reported by the release."));
  } else readinessPanel.append(errorPanel(readiness.reason, () => renderShell()));
  if (anomalies.status === "fulfilled") {
    const anomalyPage = anomalies.value;
    if (anomalyPage === null) {
      errorsPanel.append(emptyState("The source-error queue is reviewer-only. Connect an analyst session to inspect it."));
      return;
    }
    if (!anomalyPage.items.length) errorsPanel.append(emptyState("No open anomalies returned."));
    for (const item of anomalyPage.items.slice(0, 8)) {
      const row = el("div", "alert-row");
      row.append(badge(item.severity, item.severity === "critical" ? "danger" : "warning"), el("div", undefined, item.summary), el("small", "muted", `${item.target_type} · ${item.target_id}`));
      errorsPanel.append(row);
    }
  } else errorsPanel.append(errorPanel(anomalies.reason, () => renderShell()));
}

async function renderCatalog(root: HTMLElement): Promise<void> {
  const searchPanel = panel("Catalog search", "Search producer-approved assets; inspect trust state before using a metric.");
  const query = field("Search", "search", "", "GDP, SIPSA, SECOP…");
  const form = formRow(() => { catalogCursor = null; void loadCatalog(root, query.value); });
  form.append(query.parentElement as HTMLElement, submitButton("Search catalog"));
  searchPanel.append(form);
  root.append(searchPanel);
  const results = el("div", "stack"); root.append(results);
  results.append(emptyState("Enter a dataset, publisher, or subject to search the catalog."));
}

async function loadCatalog(root: HTMLElement, query: string): Promise<void> {
  const results = root.querySelector<HTMLElement>(".stack"); if (!results) return;
  const normalizedQuery = query.trim();
  if (!normalizedQuery) {
    clear(results);
    results.append(emptyState("Enter a dataset, publisher, or subject to search the catalog."));
    return;
  }
  clear(results); results.setAttribute("aria-busy", "true"); results.append(skeleton("Scanning the catalog index…"));
  const client = requireApi(results); if (!client) { results.setAttribute("aria-busy", "false"); return; }
  try {
    const response = await client.catalogSearch<CatalogResult>({ query: normalizedQuery, limit: 20, ...(catalogCursor ? { cursor: catalogCursor } : {}) }, requestOptions("catalog_review"));
    clear(results); results.setAttribute("aria-busy", "false");
    const meta = el("div", "result-meta", `${formatNumber(response.total_estimate)} assets estimated · current release`); results.append(meta);
    if (!response.items.length) results.append(emptyState("No catalog assets matched this query."));
    for (const item of response.items) results.append(catalogCard(item, root));
    if (response.next_cursor) results.append(button("Load more", () => { catalogCursor = response.next_cursor ?? null; void loadCatalog(root, normalizedQuery); }));
  } catch (error) { clear(results); results.setAttribute("aria-busy", "false"); results.append(errorPanel(error, () => void loadCatalog(root, normalizedQuery))); }
}

function catalogCard(item: CatalogItem, root: HTMLElement): HTMLElement {
  const card = el("article", "catalog-card");
  const header = el("div", "card-header");
  header.append(el("div", undefined, item.title), badge(sourceStatus(item.status), /active|approved|published/i.test(item.status) ? "success" : "warning"));
  card.append(header, el("p", "muted", `${item.publisher_name ?? "Publisher unreported"} · ${item.source_system_id} · ${item.resource_kind}`));
  const tags = el("div", "tags"); tags.append(badge(item.access_class), badge(item.current_revision_id ? "revision pinned" : "revision missing", item.current_revision_id ? "success" : "warning")); card.append(tags);
  const actions = el("div", "card-actions"); actions.append(button("Inspect asset", () => { selectedCatalogId = item.asset_id; void loadCatalogDetail(root); }, "button button-primary")); card.append(actions);
  return card;
}

async function loadCatalogDetail(root: HTMLElement): Promise<void> {
  if (!selectedCatalogId) return;
  const detail = panel("Asset detail", "Trust, schema, quality assertions and provenance. Raw rows are never requested.");
  root.prepend(detail); detail.append(skeleton());
  const client = requireApi(detail); if (!client) return;
  try {
    const [asset, revisions] = await Promise.all([
      client.catalogGetAsset<AssetDetail>(selectedCatalogId, requestOptions("catalog_review")),
      client.catalogGetRevisions<Page<Revision>>(selectedCatalogId, { limit: 50 }, requestOptions("catalog_review")),
    ]);
    clear(detail); detail.append(el("div", "panel-heading", ""));
    detail.append(el("h2", "panel-title", asset.asset.title), badge(sourceStatus(asset.asset.status), "success"));
    detail.append(el("p", "muted", `${asset.asset.publisher_name ?? "Publisher unreported"} · ${asset.asset.source_system_id}`));
    const facts = el("div", "detail-grid");
    facts.append(detailFact("Revision", asset.current_revision?.revision_id ?? "Not pinned"), detailFact("Schema fields", formatNumber(asset.schema.length)), detailFact("Quality checks", formatNumber(asset.quality_results.length)), detailFact("Warnings", formatNumber(asset.warnings.length)));
    detail.append(facts);
    if (asset.warnings.length) detail.append(el("p", "warning-text", asset.warnings.join(" · ")));
    detail.append(evidenceRail(asset.evidence));
    const revisionsPanel = panel("Revision history", "Use the revision ID as the factual anchor.");
    for (const revision of revisions.items) { const row = el("div", "status-row"); row.append(el("span", undefined, revision.revision_id), badge(revision.status, revision.status === "published" ? "success" : "neutral"), el("small", "muted", revision.retrieved_at)); revisionsPanel.append(row); }
    detail.append(revisionsPanel);
    const close = button("Close detail", () => { detail.remove(); selectedCatalogId = null; }); detail.prepend(close);
  } catch (error) { clear(detail); detail.append(errorPanel(error, () => void loadCatalogDetail(root))); }
}

function detailFact(label: string, value: string): HTMLElement { const node = el("div", "detail-fact"); node.append(el("small", "muted", label), el("strong", undefined, value)); return node; }

async function renderTerritorial(root: HTMLElement): Promise<void> {
  const search = panel("Territorial investment workspace", "Select a geography, then inspect GDP/activity, labor, CENU, SIPSA, SECOP, population, trade and macro evidence.");
  const geographyInput = field("Geography", "search", "", "Department code or name");
  const form = formRow(() => void findGeographies(root, geographyInput.value));
  form.append(geographyInput.parentElement as HTMLElement, submitButton("Find geography")); search.append(form);
  root.append(search);
  const results = el("div", "stack"); root.append(results);
  await findGeographies(root, "");
}

async function findGeographies(root: HTMLElement, query: string): Promise<void> {
  const results = root.querySelector<HTMLElement>(".stack"); if (!results) return;
  clear(results); results.append(skeleton("Loading geography index…"));
  const client = requireApi(results); if (!client) return;
  try {
    const response = await client.geographyList<Page<GeographyUnit>>({ ...(query ? { query } : {}), levels: ["department"], limit: 50 }, requestOptions("decision_support"));
    clear(results);
    if (!response.items.length) results.append(emptyState("No geography matched. Try a DANE code or department name."));
    for (const geography of response.items) { const row = el("div", "selection-row"); row.append(el("div", undefined, `${geography.name} · ${geography.code}`), badge(geography.level, "neutral"), button("Open profile", () => { selectedGeography = geography; void loadGeography(root); }, "button button-primary")); results.append(row); }
  } catch (error) { clear(results); results.append(errorPanel(error, () => void findGeographies(root, query))); }
}

async function loadGeography(root: HTMLElement): Promise<void> {
  if (!selectedGeography) return;
  const profilePanel = panel(`${selectedGeography.name} · ${selectedGeography.code}`, "Geography profile and metric evidence."); root.prepend(profilePanel); profilePanel.append(skeleton());
  const client = requireApi(profilePanel); if (!client) return;
  try {
    const [profile, definitions] = await Promise.all([
      client.geographyProfile<GeographyProfile>(selectedGeography.geography_id, {}, requestOptions("decision_support")),
      client.metricList<Page<MetricDefinition>>({ current_only: true, limit: 100 }, requestOptions("decision_support")),
    ]);
    metrics = definitions.items;
    clear(profilePanel); profilePanel.append(button("Close profile", () => profilePanel.remove()));
    profilePanel.append(el("h2", "panel-title", `${profile.geography.name} profile`), badge(`as of ${profile.as_of}`, "neutral"));
    profilePanel.append(el("p", "muted", profile.caveats.join(" · ") || "No caveats returned by the public API."));
    profilePanel.append(detailFact("Profile metrics", formatNumber(profile.metrics.length)), detailFact("Source revisions", formatNumber(profile.source_revision_ids.length)));
    const metricGrid = el("div", "journey-grid");
    for (const domain of ["GDP / activity", "Labor", "CENU", "SIPSA", "SECOP", "Population", "DIAN trade", "BanRep macro"] as const) metricGrid.append(metricCard(domain, root, profile));
    profilePanel.append(metricGrid, evidenceRail([]));
  } catch (error) { clear(profilePanel); profilePanel.append(errorPanel(error, () => void loadGeography(root))); }
}

function metricCard(domain: string, root: HTMLElement, profile?: GeographyProfile): HTMLElement {
  const card = el("article", "journey-card");
  card.append(el("span", "eyebrow", domain), el("h3", undefined, domain));
  const candidates = metrics.filter((metric) => metricDomain(`${metric.metric_code} ${metric.display_name} ${metric.description}`) === domain);
  if (!candidates.length) { card.append(badge("not promoted", "neutral"), el("p", "muted", "No current metric definition was returned for this domain.")); return card; }
  const firstCandidate = candidates[0];
  if (!firstCandidate) return card;
  const select = selectField("Metric", candidates.map((metric) => ({ value: metric.current_version_id, label: metric.display_name })));
  const output = el("div", "metric-output");
  if (select.parentElement) card.append(select.parentElement, button("Run approved metric", () => void runMetric(candidates.find((item) => item.current_version_id === select.value) ?? firstCandidate, root, output, profile), "button button-primary"), output);
  return card;
}

async function runMetric(metric: MetricDefinition, root: HTMLElement, output: HTMLElement, profile?: GeographyProfile): Promise<void> {
  clear(output); output.append(skeleton(`Running ${metric.display_name}…`));
  const client = requireApi(root); if (!client) return;
  try {
    const result = await client.metricRun<MetricResult>(metric.current_version_id, { parameters: { ...(profile ? { geography_id: profile.geography.geography_id, geography_code: profile.geography.code } : {}) } }, { ...requestOptions("decision_support"), idempotencyKey: crypto.randomUUID() });
    clear(output); output.append(badge(statusFromRows(metricRows(result)), statusFromRows(metricRows(result)) === "available" ? "success" : "warning"));
    output.append(el("small", "muted", `${result.rows.length} rows · result ${result.result_hash.hex_digest}`));
    if (result.warnings.length) output.append(el("p", "warning-text", result.warnings.join(" · ")));
    if (result.evidence.length) output.append(evidenceRail(result.evidence, "Metric evidence"));
  } catch (error) { clear(output); output.append(errorPanel(error, () => void runMetric(metric, root, output, profile))); }
}

async function renderCounterparty(root: HTMLElement): Promise<void> {
  const search = panel("Company / counterparty review", "Entity resolution and relationship signals are candidates for analyst review, never legal conclusions.");
  const input = field("Entity", "search", "", "Name or public identifier");
  const form = formRow(() => void findEntities(root, input.value));
  form.append(input.parentElement as HTMLElement, submitButton("Find entity"));
  search.append(form);
  root.append(search);
  root.append(el("div", "notice notice-warning", "Candidate signal only. No legal, compliance, wrongdoing, investment, or eligibility conclusion is generated by this workspace."));
  const results = el("div", "stack");
  results.append(emptyState("Enter a company name or public identifier to search."));
  root.append(results);
}

async function findEntities(root: HTMLElement, query: string): Promise<void> {
  const results = root.querySelector<HTMLElement>(".stack"); if (!results) return;
  const normalizedQuery = query.trim();
  if (!normalizedQuery) {
    clear(results);
    results.append(emptyState("Enter a company name or public identifier to search."));
    return;
  }
  clear(results); results.append(skeleton("Searching public entity index…"));
  const client = requireApi(results); if (!client) return;
  try {
    const response = await client.entitySearch<Page<EntitySummary>>({ query: normalizedQuery, limit: 20 }, requestOptions("counterparty_review"));
    clear(results); if (!response.items.length) results.append(emptyState("No entity matched this query."));
    for (const entity of response.items) { const row = el("div", "selection-row"); row.append(el("div", undefined, entity.preferred_name), badge(entity.status), button("Review", () => { selectedEntity = entity; void loadEntity(root); }, "button button-primary")); results.append(row); }
  } catch (error) { clear(results); results.append(errorPanel(error, () => void findEntities(root, normalizedQuery))); }
}

async function loadEntity(root: HTMLElement): Promise<void> {
  if (!selectedEntity) return;
  const review = panel(selectedEntity.preferred_name, "Counterparty evidence, relationships and source coverage."); root.prepend(review); review.append(skeleton());
  const client = requireApi(review); if (!client) return;
  try {
    const [detail, relationships] = await Promise.all([
      client.entityGet<EntityDetail>(selectedEntity.entity_id, requestOptions("counterparty_review")),
      client.entityRelationships<Page<Relationship>>(selectedEntity.entity_id, { direction: "both", limit: 50 }, requestOptions("counterparty_review")),
    ]);
    clear(review); review.append(button("Close review", () => review.remove()), el("h2", "panel-title", detail.preferred_name), badge(`status · ${detail.status}`, "neutral"));
    review.append(el("p", "notice notice-warning", "Candidate signal only. Verify against official sources. This is not a legal or compliance conclusion."));
    const sourceGrid = el("div", "journey-grid");
    for (const label of ["Supersoc financials", "SECOP contracts / processes", "Sanctions / official lookup"] as const) {
      const card = el("article", "journey-card"); card.append(el("h3", undefined, label));
      const hasSource = detail.source_asset_ids.length > 0 || detail.evidence.length > 0;
      card.append(badge(hasSource ? "evidence present" : "not promoted", hasSource ? "success" : "neutral"));
      card.append(el("p", "muted", hasSource ? "Inspect returned receipts and official links; the frontend does not infer a finding." : "No promoted evidence was returned for this domain.")); sourceGrid.append(card);
    }
    review.append(sourceGrid);
    const relationshipsPanel = panel("Organization relationships", "Unresolved and review-required joins remain visible.");
    if (!relationships.items.length) relationshipsPanel.append(emptyState("No relationships returned."));
    for (const item of relationships.items) { const row = el("div", "status-row"); row.append(el("span", undefined, `${item.source_entity_id} → ${item.target_entity_id}`), badge(item.review_status, "warning"), el("small", "muted", item.relationship_type)); relationshipsPanel.append(row); }
    review.append(relationshipsPanel, evidenceRail(detail.evidence));
    if (detail.warnings.length) review.append(el("p", "warning-text", detail.warnings.join(" · ")));
  } catch (error) { clear(review); review.append(errorPanel(error, () => void loadEntity(root))); }
}

async function renderMarket(root: HTMLElement): Promise<void> {
  const intro = panel("Market monitoring", "Track approved SIPSA, BanRep macro, DIAN trade and regional-demand metrics with provisional/suppressed states visible.");
  intro.append(el("p", "muted", "Metric results are evidence-backed observations. Trend interpretation is an analyst note, not an automatic recommendation.")); root.append(intro);
  const grid = el("div", "journey-grid"); root.append(grid); const client = requireApi(root); if (!client) return;
  try { const response = await client.metricList<Page<MetricDefinition>>({ current_only: true, limit: 100 }, requestOptions("market_monitoring")); metrics = response.items; for (const domain of ["SIPSA", "BanRep macro", "DIAN trade", "Regional demand"] as const) grid.append(metricCard(domain, root)); }
  catch (error) { grid.append(errorPanel(error, () => renderShell())); }
}

async function renderCases(root: HTMLElement): Promise<void> {
  const createPanel = panel("Case workspace", "Keep analyst notes and evidence receipts together; cases do not create automatic findings.");
  const title = field("New case", "text", "", "Case title");
  const createCase = async () => { const client = requireApi(createPanel); if (!client || !title.value.trim()) return; try { await client.caseCreate<CaseDetail>({ title: title.value.trim(), description: "", purpose_code: "decision_support", classification: "standard" }, { ...requestOptions("case_management"), idempotencyKey: crypto.randomUUID() }); await renderCaseList(root); } catch (error) { createPanel.append(errorPanel(error)); } };
  const form = formRow(() => void createCase()); form.append(title.parentElement as HTMLElement, submitButton("Create case")); createPanel.append(form); root.append(createPanel);
  const list = el("div", "stack"); root.append(list); await renderCaseList(root);
}

async function renderCaseList(root: HTMLElement): Promise<void> {
  const list = root.querySelector<HTMLElement>(".stack"); if (!list) return;
  clear(list); list.append(skeleton("Loading cases…")); const client = requireApi(list); if (!client) return;
  try { const response = await client.caseList<Page<CaseSummary>>({ limit: 50 }, requestOptions("case_management")); clear(list); if (!response.items.length) list.append(emptyState("No cases yet.")); for (const item of response.items) { const row = el("div", "selection-row"); row.append(el("div", undefined, item.title), badge(item.status), button("Open", () => { selectedCase = item; void loadCase(root); }, "button button-primary")); list.append(row); } }
  catch (error) { clear(list); list.append(errorPanel(error, () => void renderCaseList(root))); }
}

async function loadCase(root: HTMLElement): Promise<void> {
  if (!selectedCase) return; const client = requireApi(root); if (!client) return;
  const node = panel(selectedCase.title, "Case detail and analyst notes."); root.prepend(node); node.append(skeleton());
  try { const detail = await client.caseGet<CaseDetail>(selectedCase.case_id, requestOptions("case_management")); clear(node); node.append(button("Close case", () => node.remove()), el("h2", "panel-title", detail.title), badge(detail.status)); node.append(el("p", "muted", detail.description ?? "No description.")); for (const note of detail.recent_notes) { const row = el("div", "note-row"); row.append(el("p", undefined, note.body), el("small", "muted", note.created_at)); row.append(evidenceRail(note.evidence, "Note evidence")); node.append(row); } } catch (error) { clear(node); node.append(errorPanel(error, () => void loadCase(root))); }
}

async function renderReports(root: HTMLElement): Promise<void> {
  const reportPanel = panel("Evidence-native reports", "Generate a journey report from approved views. Every factual section must retain evidence and source status.");
  const template = selectField("Journey", [{ value: "territorial-investment-brief", label: "Territorial investment brief" }, { value: "company-counterparty-review", label: "Company / counterparty review" }, { value: "market-monitoring", label: "Market monitoring" }]);
  const geographyVersion = field("Geography version", "text", "", "Pinned geography version ID");
  const geographyCode = field("Geography code", "text", "", "DIVIPOLA or country code");
  const periodStart = field("Period start", "date");
  const periodEnd = field("Period end", "date");
  const unit = field("Unit", "text", "", "Approved metric unit");
  const sourceRevision = field("Source revision", "text", "", "Pinned source revision ID");
  const entityId = field("Entity ID", "text", "", "Required for counterparty review");
  const submitReport = () => void requestReport(root, template.value, {
    geography_version_id: geographyVersion.value.trim(),
    geography_code: geographyCode.value.trim(),
    period_start: periodStart.value,
    period_end: periodEnd.value,
    unit: unit.value.trim(),
    source_revision_id: sourceRevision.value.trim(),
    ...(entityId.value.trim() ? { entity_id: entityId.value.trim() } : {}),
  });
  const form = formRow(submitReport);
  form.append(
    template.parentElement as HTMLElement,
    geographyVersion.parentElement as HTMLElement,
    geographyCode.parentElement as HTMLElement,
    periodStart.parentElement as HTMLElement,
    periodEnd.parentElement as HTMLElement,
    unit.parentElement as HTMLElement,
    sourceRevision.parentElement as HTMLElement,
    entityId.parentElement as HTMLElement,
    submitButton("Request report"),
  );
  reportPanel.append(form);
  reportPanel.append(el("p", "muted", "Reports require explicit pinned geography, time, unit, and source-revision inputs. They may remain provisional, suppressed, or source-pending; the client never turns a report into an automatic investment, legal, or compliance conclusion.")); root.append(reportPanel);
  const output = el("div", "stack"); output.id = "report-output"; root.append(output);
}

async function requestReport(root: HTMLElement, templateCode: string, parameters: Record<string, string>): Promise<void> {
  const output = root.querySelector<HTMLElement>("#report-output"); if (!output) return; clear(output); output.append(skeleton("Submitting report request…")); const client = requireApi(output); if (!client) return;
  const required = ["geography_version_id", "geography_code", "period_start", "period_end", "unit", "source_revision_id"];
  const missing = required.filter((name) => !parameters[name]);
  if (templateCode === "company-counterparty-review" && !parameters.entity_id) missing.push("entity_id");
  if (missing.length) {
    clear(output);
    output.append(errorPanel(new Error(`Required report inputs missing: ${missing.join(", ")}`)));
    return;
  }
  if ((parameters.period_start ?? "") > (parameters.period_end ?? "")) {
    clear(output);
    output.append(errorPanel(new Error("Period start must not be after period end.")));
    return;
  }
  try { const report = await client.reportCreate<ReportState>({ template_code: templateCode, template_version: 1, locale: "es-CO", parameters }, { ...requestOptions("decision_support"), idempotencyKey: crypto.randomUUID() }); await showReport(output, report, client); }
  catch (error) { clear(output); output.append(errorPanel(error, () => void requestReport(root, templateCode, parameters))); }
}

async function showReport(output: HTMLElement, initial: ReportState, client: PublicApiClient): Promise<void> {
  if (reportPollTimer) window.clearTimeout(reportPollTimer);
  clear(output); const node = panel(initial.template_code, "Report lifecycle and artifact receipts."); node.append(badge(initial.status, /ready_for_review|released/i.test(initial.status) ? "success" : "warning"), el("p", "muted", `Report ${initial.report_id} · parameters ${initial.parameters_hash.hex_digest}`)); output.append(node);
  if (initial.result?.warnings.length) node.append(el("p", "warning-text", initial.result.warnings.join(" · ")));
  if (["ready_for_review", "released"].includes(initial.status.toLowerCase())) { for (const artifact of initial.result?.artifacts ?? []) node.append(button(`Download ${artifact.kind}`, () => void downloadArtifact(initial.report_id, artifact.kind, client), "button button-secondary")); return; }
  if (initial.status.toLowerCase() === "failed") return;
  reportPollTimer = window.setTimeout(async () => { try { await showReport(output, await client.reportGet<ReportState>(initial.report_id, requestOptions("decision_support")), client); } catch (error) { clear(output); output.append(errorPanel(error)); } }, 1500);
}

async function downloadArtifact(reportId: string, kind: string, client: PublicApiClient): Promise<void> {
  try { const artifact = await client.reportArtifact(reportId, kind, requestOptions("decision_support")); const url = URL.createObjectURL(artifact.blob); const link = el("a", "evidence-link", `Download ${kind}`) as HTMLAnchorElement; link.href = url; link.download = `${reportId}-${kind}`; link.click(); window.setTimeout(() => URL.revokeObjectURL(url), 1000); }
  catch (error) { const output = document.querySelector<HTMLElement>("#report-output"); if (output) output.append(errorPanel(error)); }
}

function boot(): void {
  if (runtime.apiBaseUrl && runtime.releaseId && !runtime.apiBaseUrl.startsWith("__")) {
    try { api = new PublicApiClient({ baseUrl: runtime.apiBaseUrl, releaseId: runtime.releaseId, tokenProvider: tokenStore.get, fetch: createPilotFetch(runtime.apiBaseUrl, window.location.origin) }); } catch (error) { console.error("CPDI client configuration rejected", error); }
  }
  renderShell();
}

boot();
