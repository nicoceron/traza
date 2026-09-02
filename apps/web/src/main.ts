import { CpdiApiError, CpdiTransportError, PublicApiClient } from "../../web-contract/client/index.js";
import type { RequestOptions } from "../../web-contract/client/types.js";
import type {
  AssetDetail,
  CatalogItem,
  CatalogResult,
  CoverageResult,
  EntityDetail,
  EntitySummary,
  EvidenceRef,
  HealthReady,
  Page,
  Relationship,
  Revision,
} from "./models.js";
import {
  FINANCIAL_METRICS,
  companyCoverageCards,
  counterpartyId,
  errorKind,
  financialYearRows,
  formatNumber,
  humanizeStatus,
  latestFactValue,
  numericChangePercent,
  relationshipSummary,
  shortId,
} from "./ui-model.js";
import type { FinancialMetricKey } from "./ui-model.js";
import { createPilotFetch } from "./public-proxy.js";

type View = "company" | "financials" | "procurement" | "relationships" | "sources" | "dossier" | "catalog";

interface CompanySnapshot {
  detail: EntityDetail;
  relationships: Relationship[];
  relationshipsComplete: boolean;
  relationshipPages: number;
  relationshipError: unknown | null;
  counterparties: ReadonlyMap<string, EntityDetail>;
}

const DEFAULT_COMPANY_QUERY = "DISTRACOM";
const RELATIONSHIP_PAGE_LIMIT = 100;
const MAX_RELATIONSHIP_PAGES = 8;
const MAX_NAMED_COUNTERPARTIES = 12;
const NAV_ITEMS: Array<{ view: View; label: string; eyebrow: string }> = [
  { view: "company", label: "Company 360", eyebrow: "Identity & scope" },
  { view: "financials", label: "Financials", eyebrow: "Supersoc history" },
  { view: "procurement", label: "Procurement", eyebrow: "SECOP activity" },
  { view: "relationships", label: "Relationships", eyebrow: "Evidence graph" },
  { view: "sources", label: "Sources & evidence", eyebrow: "Coverage & provenance" },
  { view: "dossier", label: "Review dossier", eyebrow: "Exportable brief" },
  { view: "catalog", label: "Data catalog", eyebrow: "National inventory" },
];

let api: PublicApiClient | null = null;
let activeView: View = "company";
let selectedEntity: EntitySummary | null = null;
let companySnapshot: CompanySnapshot | null = null;
let companyLoadPromise: Promise<CompanySnapshot> | null = null;
let healthPromise: Promise<HealthReady> | null = null;
let procurementVisibleCount = 40;

const app = document.querySelector<HTMLDivElement>("#app");
if (!app) throw new Error("APP_ROOT_MISSING");
const appRoot = app;
const runtime = (await import("./config.js")).runtimeConfig;

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function clear(node: Element): void {
  while (node.firstChild) node.removeChild(node.firstChild);
}

function button(text: string, onClick: () => void, className = "button button-secondary"): HTMLButtonElement {
  const node = el("button", className, text);
  node.type = "button";
  node.addEventListener("click", onClick);
  return node;
}

function submitButton(text: string): HTMLButtonElement {
  const node = el("button", "button button-primary", text);
  node.type = "submit";
  return node;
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

function field(label: string, value: string, placeholder: string): HTMLInputElement {
  const wrap = el("label", "field");
  wrap.append(el("span", "field-label", label));
  const input = el("input") as HTMLInputElement;
  input.type = "search";
  input.value = value;
  input.placeholder = placeholder;
  wrap.append(input);
  return input;
}

function skeleton(message = "Loading promoted evidence…"): HTMLElement {
  const node = el("div", "loading", message);
  node.setAttribute("role", "status");
  node.setAttribute("aria-live", "polite");
  return node;
}

function emptyState(message: string): HTMLElement {
  const node = el("div", "empty-state", message);
  node.setAttribute("role", "status");
  return node;
}

function requestOptions(purposeCode = "public_company_demo"): RequestOptions {
  return { purposeCode };
}

function safeLink(parent: HTMLElement, uri: unknown, label: string): void {
  if (typeof uri !== "string" || !uri.startsWith("https://")) return;
  const link = el("a", "evidence-link", label) as HTMLAnchorElement;
  link.href = uri;
  link.target = "_blank";
  link.rel = "noreferrer";
  parent.append(link);
}

function evidenceRail(evidence: EvidenceRef[], title = "Evidence receipts", limit = 24): HTMLElement {
  const node = panel(title, "Every displayed fact remains tied to a source revision or receipt.", "panel evidence-panel");
  const unique = new Map(evidence.map((item) => [item.evidence_id, item]));
  const items = [...unique.values()];
  const heading = node.querySelector<HTMLElement>(".panel-heading");
  heading?.append(badge(`${items.length} unique`, "success"));
  const body = el("div", "evidence-list");
  if (!items.length) body.append(emptyState("No public evidence receipt was returned."));
  for (const item of items.slice(0, limit)) {
    const row = el("div", "evidence-row");
    const copy = el("div");
    copy.append(el("strong", undefined, item.label || shortId(item.evidence_id)));
    copy.append(el("small", "muted mono", `${item.evidence_type} · ${item.access_class}`));
    if (item.source_revision_id) copy.append(el("small", "muted mono", shortId(item.source_revision_id, 10)));
    row.append(copy);
    safeLink(row, item.uri, "Official source");
    body.append(row);
  }
  if (items.length > limit) body.append(el("p", "muted", `${formatNumber(items.length - limit)} additional receipts are retained but collapsed here.`));
  node.append(body);
  return node;
}

function errorPanel(error: unknown, retry?: () => void): HTMLElement {
  const node = el("div", "api-error");
  node.setAttribute("role", "alert");
  let title = "Request failed";
  let detail = "The public read service did not return a usable response.";
  let code = "UNKNOWN";
  let tone = "danger";
  if (error instanceof CpdiApiError) {
    const kind = errorKind(error.status);
    title = kind === "degraded" ? "Data service unavailable" : kind === "auth" ? "Public session unavailable" : "Source or API error";
    detail = error.envelope?.error.safe_message ?? detail;
    code = error.envelope?.error.code ?? `HTTP_${error.status}`;
    tone = kind === "degraded" ? "warning" : "danger";
  } else if (error instanceof CpdiTransportError) {
    title = "Local connection unavailable";
    detail = "The analyst console could not reach the local CPDI service.";
    code = error.code;
    tone = "warning";
  } else if (error instanceof Error) {
    detail = error.message;
  }
  node.append(badge(title, tone), el("strong", "error-title", detail), el("small", "muted mono", code));
  if (retry) node.append(button("Retry", retry));
  return node;
}

function requireApi(parent: HTMLElement): PublicApiClient | null {
  if (api) return api;
  parent.append(errorPanel(new Error("The API build configuration is missing.")));
  return null;
}

function detailFact(label: string, value: string, note?: string): HTMLElement {
  const node = el("div", "detail-fact");
  node.append(el("small", "muted", label), el("strong", undefined, value));
  if (note) node.append(el("small", "muted", note));
  return node;
}

function formatDate(value: string | null | undefined): string {
  return value ? value.slice(0, 10) : "—";
}

function formatTimestamp(value: string): string {
  const parsed = new Date(value);
  return Number.isNaN(parsed.valueOf()) ? value : new Intl.DateTimeFormat("en-CA", { dateStyle: "medium", timeStyle: "short" }).format(parsed);
}

function toneForStatus(value: string): string {
  return /active|approved|published|available|ready/i.test(value) ? "success" : /review|pending|provisional/i.test(value) ? "warning" : "neutral";
}

function renderShell(): void {
  clear(appRoot);
  const skip = el("a", "skip-link", "Skip to content") as HTMLAnchorElement;
  skip.href = "#main-content";
  appRoot.append(skip);

  const shell = el("div", "shell");
  const sidebar = el("aside", "sidebar");
  const brand = el("div", "brand");
  brand.append(el("span", "brand-mark", "C"), el("div", undefined, "CPDI"), el("small", "muted", "Colombian public intelligence"));
  sidebar.append(brand);
  const nav = el("nav", "nav");
  nav.setAttribute("aria-label", "Primary navigation");
  NAV_ITEMS.forEach((item, index) => {
    const action = button(`${String(index + 1).padStart(2, "0")}  ${item.label}`, () => {
      activeView = item.view;
      renderShell();
      document.querySelector<HTMLElement>("#main-content")?.focus();
    }, `nav-item${activeView === item.view ? " nav-item-active" : ""}`);
    if (activeView === item.view) action.setAttribute("aria-current", "page");
    nav.append(action);
  });
  sidebar.append(nav);
  const sidebarFoot = el("div", "sidebar-foot");
  sidebarFoot.append(badge("local pilot", "success"), el("small", "muted", "Read-only · source-asserted · review required"));
  sidebar.append(sidebarFoot);
  shell.append(sidebar);

  const main = el("main", "main");
  main.id = "main-content";
  main.tabIndex = -1;
  const topbar = el("header", "topbar");
  const title = NAV_ITEMS.find((item) => item.view === activeView) ?? NAV_ITEMS[0];
  const heading = el("div");
  heading.append(el("span", "eyebrow", title?.eyebrow ?? "Analyst console"), el("h1", undefined, title?.label ?? "Company intelligence"));
  const release = el("div", "session");
  const health = el("span", "badge badge-neutral", "Checking local API");
  release.append(health, el("small", "muted mono", runtime.releaseId));
  topbar.append(heading, release);
  main.append(topbar);
  const view = el("div", "view");
  main.append(view);
  shell.append(main);
  appRoot.append(shell);
  void renderHealth(health);
  void renderView(view);
}

async function renderHealth(target: HTMLElement): Promise<void> {
  const client = api;
  if (!client) {
    target.className = "badge badge-danger";
    target.textContent = "API not configured";
    return;
  }
  healthPromise ??= client.healthReady<HealthReady>(requestOptions("public_health"));
  try {
    const health = await healthPromise;
    target.className = `badge badge-${health.ready ? "success" : "warning"}`;
    target.textContent = health.ready ? "Local API ready" : "Local API degraded";
  } catch {
    healthPromise = null;
    target.className = "badge badge-warning";
    target.textContent = "Local API unavailable";
  }
}

async function renderView(root: HTMLElement): Promise<void> {
  if (activeView === "catalog") {
    await renderCatalog(root);
    return;
  }
  if (activeView === "company") await withCompany(root, renderCompany360);
  if (activeView === "financials") await withCompany(root, renderFinancials);
  if (activeView === "procurement") await withCompany(root, renderProcurement);
  if (activeView === "relationships") await withCompany(root, renderRelationships);
  if (activeView === "sources") await withCompany(root, renderSources);
  if (activeView === "dossier") await withCompany(root, renderDossier);
}

function companySearchPanel(): HTMLElement {
  const search = panel("Search another organization", "Only promoted public legal-entity records are returned; identifiers remain masked.", "panel company-search");
  const input = field("Company name or public identifier", selectedEntity?.preferred_name ?? DEFAULT_COMPANY_QUERY, "Company name or NIT");
  const form = el("form", "form-row");
  const results = el("div", "search-results");
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    void searchCompanies(input.value, results);
  });
  form.append(input.parentElement as HTMLElement, submitButton("Search"));
  search.append(form, results);
  return search;
}

async function searchCompanies(query: string, output: HTMLElement): Promise<void> {
  const normalized = query.trim();
  clear(output);
  if (!normalized) {
    output.append(emptyState("Enter a company name or public identifier."));
    return;
  }
  output.append(skeleton("Searching promoted entities…"));
  const client = requireApi(output);
  if (!client) return;
  try {
    const page = await client.entitySearch<Page<EntitySummary>>({ query: normalized, limit: 12 }, requestOptions());
    clear(output);
    if (!page.items.length) {
      output.append(emptyState("No promoted organization matched this search. This is a bounded platform result, not proof that the entity does not exist."));
      return;
    }
    for (const entity of page.items) {
      const row = el("div", "selection-row");
      const copy = el("div");
      copy.append(el("strong", undefined, entity.preferred_name));
      copy.append(el("small", "muted", entity.identifiers.map((item) => `${item.scheme} ${item.value_masked}`).join(" · ") || "No display identifier"));
      row.append(copy, badge(entity.status, toneForStatus(entity.status)), button("Open dossier", () => selectCompany(entity), "button button-primary"));
      output.append(row);
    }
  } catch (error) {
    clear(output);
    output.append(errorPanel(error, () => void searchCompanies(normalized, output)));
  }
}

function selectCompany(entity: EntitySummary): void {
  selectedEntity = entity;
  companySnapshot = null;
  companyLoadPromise = null;
  procurementVisibleCount = 40;
  activeView = "company";
  renderShell();
}

async function ensureCompany(client: PublicApiClient): Promise<CompanySnapshot> {
  if (companySnapshot) return companySnapshot;
  if (companyLoadPromise) return companyLoadPromise;
  companyLoadPromise = (async () => {
    let entity = selectedEntity;
    if (!entity) {
      const search = await client.entitySearch<Page<EntitySummary>>({ query: DEFAULT_COMPANY_QUERY, entity_types: ["legal_entity"], limit: 10 }, requestOptions());
      entity = search.items.find((item) => item.preferred_name.toLocaleUpperCase().includes(DEFAULT_COMPANY_QUERY)) ?? search.items[0] ?? null;
      if (!entity) throw new Error("No promoted starter company is available.");
      selectedEntity = entity;
    }
    const detail = await client.entityGet<EntityDetail>(entity.entity_id, requestOptions());
    const relationships: Relationship[] = [];
    let cursor: string | null = null;
    let relationshipPages = 0;
    let relationshipsComplete = false;
    let relationshipError: unknown | null = null;
    try {
      do {
        const page: Page<Relationship> = await client.entityRelationships<Page<Relationship>>(
          entity.entity_id,
          { direction: "both", limit: RELATIONSHIP_PAGE_LIMIT, ...(cursor ? { cursor } : {}) },
          requestOptions(),
        );
        relationships.push(...page.items);
        relationshipPages += 1;
        cursor = page.next_cursor ?? null;
      } while (cursor && relationshipPages < MAX_RELATIONSHIP_PAGES);
      relationshipsComplete = cursor === null;
    } catch (error) {
      relationshipError = error;
    }

    const frequencies = new Map<string, number>();
    for (const relationship of relationships) {
      const id = counterpartyId(relationship, detail.entity_id);
      frequencies.set(id, (frequencies.get(id) ?? 0) + 1);
    }
    const topIds = [...frequencies.entries()]
      .sort((left, right) => right[1] - left[1] || left[0].localeCompare(right[0]))
      .slice(0, MAX_NAMED_COUNTERPARTIES)
      .map(([id]) => id);
    const counterparties = new Map<string, EntityDetail>();
    const details = await Promise.allSettled(topIds.map((id) => client.entityGet<EntityDetail>(id, requestOptions())));
    details.forEach((result, index) => {
      const id = topIds[index];
      if (result.status === "fulfilled" && id) counterparties.set(id, result.value);
    });
    return { detail, relationships, relationshipsComplete, relationshipPages, relationshipError, counterparties };
  })();
  try {
    companySnapshot = await companyLoadPromise;
    return companySnapshot;
  } catch (error) {
    companyLoadPromise = null;
    throw error;
  }
}

async function withCompany(
  root: HTMLElement,
  renderer: (snapshot: CompanySnapshot, target: HTMLElement, client: PublicApiClient) => void | Promise<void>,
): Promise<void> {
  root.append(companySearchPanel());
  const target = el("div", "company-workspace");
  target.append(skeleton("Loading company identity, financials, procurement, and evidence…"));
  root.append(target);
  const client = requireApi(target);
  if (!client) return;
  try {
    const snapshot = await ensureCompany(client);
    if (!target.isConnected) return;
    clear(target);
    await renderer(snapshot, target, client);
  } catch (error) {
    if (!target.isConnected) return;
    clear(target);
    target.append(errorPanel(error, () => {
      companySnapshot = null;
      companyLoadPromise = null;
      renderShell();
    }));
  }
}

function companyHero(snapshot: CompanySnapshot): HTMLElement {
  const { detail } = snapshot;
  const hero = el("section", "company-hero");
  const copy = el("div", "company-hero-copy");
  copy.append(el("span", "eyebrow", "PROMOTED PUBLIC ORGANIZATION"), el("h2", "company-name", detail.preferred_name));
  const identifiers = detail.identifiers.map((item) => `${item.scheme} ${item.value_masked}${item.verified ? " · verified bridge" : ""}`).join(" · ");
  copy.append(el("p", "muted", identifiers || "No public display identifier returned."));
  const tags = el("div", "tags");
  tags.append(badge(detail.status, toneForStatus(detail.status)), badge(detail.entity_type), badge("source asserted", "warning"));
  copy.append(tags);
  const facts = el("div", "company-hero-facts");
  facts.append(
    detailFact("Macrosector", String(latestFactValue(detail.facts, "macrosector") ?? "—")),
    detailFact("Domicile", [latestFactValue(detail.facts, "domicile_city"), latestFactValue(detail.facts, "domicile_department")].filter(Boolean).join(", ") || "—"),
    detailFact("Updated", formatTimestamp(detail.updated_at)),
  );
  hero.append(copy, facts);
  return hero;
}

function relationshipNotice(snapshot: CompanySnapshot): HTMLElement | null {
  if (snapshot.relationshipError) return errorPanel(snapshot.relationshipError, () => {
    companySnapshot = null;
    companyLoadPromise = null;
    renderShell();
  });
  if (!snapshot.relationshipsComplete) return el("div", "notice notice-warning", `Relationship retrieval stopped at the bounded ${MAX_RELATIONSHIP_PAGES}-page safety cap. Counts shown are lower bounds.`);
  return null;
}

function coverageForSnapshot(snapshot: CompanySnapshot): ReturnType<typeof companyCoverageCards> {
  const cards = companyCoverageCards(snapshot.detail.source_asset_ids, snapshot.detail.facts, snapshot.relationships);
  if (!snapshot.relationshipError) return cards;
  return cards.map((card) => card.title === "SECOP contracts / processes" ? {
    ...card,
    status: "temporarily unavailable",
    tone: "warning" as const,
    description: "The promoted relationship source exists, but its read endpoint failed during this request. No absence inference is permitted.",
  } : card);
}

function renderCompany360(snapshot: CompanySnapshot, target: HTMLElement): void {
  target.append(companyHero(snapshot));
  target.append(el("div", "notice notice-warning", "This is a source-backed review workspace, not a compliance clearance, sanctions result, guilt finding, credit score, or investment recommendation."));
  const years = financialYearRows(snapshot.detail.facts);
  const relations = relationshipSummary(snapshot.relationships, snapshot.detail.entity_id);
  const stats = el("div", "stat-grid");
  stats.append(
    detailFact("Financial history", `${years.length} years`, years.length ? `${years[0]?.year}–${years.at(-1)?.year}` : "No promoted history"),
    detailFact("Procurement relationships", snapshot.relationshipsComplete ? formatNumber(relations.total) : `${formatNumber(relations.total)}+`, `${formatNumber(relations.uniqueCounterparties)} public counterparties`),
    detailFact("Observed period", relations.earliestDate && relations.latestDate ? `${formatDate(relations.earliestDate)} → ${formatDate(relations.latestDate)}` : "—", "Based on relationship validity dates"),
    detailFact("Evidence coverage", `${snapshot.detail.source_asset_ids.length} entity sources`, `${collectEvidence(snapshot).length} unique receipts across this loaded dossier`),
  );
  target.append(stats);

  const coverage = panel("Screening coverage", "What this dossier can and cannot currently answer.");
  const grid = el("div", "coverage-grid");
  for (const item of coverageForSnapshot(snapshot)) {
    const card = el("article", "coverage-card");
    card.append(el("h3", undefined, item.title), badge(item.status, item.tone), el("p", "muted", item.description));
    grid.append(card);
  }
  coverage.append(grid);
  target.append(coverage);

  const summary = panel("Observed profile", "Latest source-asserted company facts and recent procurement evidence.");
  const split = el("div", "two-column");
  const profile = el("div", "fact-list");
  for (const [label, factType] of [["Legal names", "names"], ["Macrosector", "macrosector"], ["City", "domicile_city"], ["Department", "domicile_department"]] as const) {
    const value = factType === "names" ? snapshot.detail.names.join(" · ") : String(latestFactValue(snapshot.detail.facts, factType) ?? "—");
    const row = el("div", "fact-row");
    row.append(el("span", "muted", label), el("strong", undefined, value));
    profile.append(row);
  }
  const recent = el("div", "compact-list");
  const sorted = [...snapshot.relationships].sort((left, right) => String(right.valid_from ?? "").localeCompare(String(left.valid_from ?? "")));
  if (!sorted.length) recent.append(emptyState(snapshot.relationshipError ? "Relationship evidence could not be loaded." : "No promoted procurement relationship was returned."));
  for (const relationship of sorted.slice(0, 8)) recent.append(relationshipCompactRow(relationship, snapshot));
  split.append(profile, recent);
  summary.append(split);
  target.append(summary);
  const notice = relationshipNotice(snapshot);
  if (notice) target.append(notice);
}

function renderFinancials(snapshot: CompanySnapshot, target: HTMLElement): void {
  target.append(companyHero(snapshot));
  const rows = financialYearRows(snapshot.detail.facts);
  const intro = panel("Supersociedades financial history", "Source-reported values by fiscal year. The promoted source did not declare a usable unit, so no currency or magnitude is inferred.");
  intro.append(el("div", "notice notice-warning", "Values below are intentionally labeled “source unit unspecified.” Compare trends only; do not interpret them as pesos, millions, or billions without opening the official methodology."));
  const trends = el("div", "trend-grid");
  for (const metric of FINANCIAL_METRICS) trends.append(financialTrendCard(metric.key, metric.label, rows));
  intro.append(trends);
  target.append(intro);

  const history = panel("Annual values", `${rows.length} fiscal years · ${rows.reduce((count, row) => count + Object.keys(row.values).length, 0)} promoted financial observations.`);
  if (!rows.length) {
    history.append(emptyState("No promoted financial facts were returned for this entity."));
  } else {
    const tableWrap = el("div", "table-wrap");
    const table = el("table", "data-table");
    const caption = el("caption", undefined, "Source-reported financial observations by year");
    const head = el("thead");
    const headRow = el("tr");
    headRow.append(el("th", undefined, "Year"));
    for (const metric of FINANCIAL_METRICS) headRow.append(el("th", undefined, metric.label));
    headRow.append(el("th", undefined, "Evidence"));
    head.append(headRow);
    const body = el("tbody");
    for (const row of [...rows].reverse()) {
      const tr = el("tr");
      tr.append(el("td", "table-key", String(row.year)));
      for (const metric of FINANCIAL_METRICS) tr.append(el("td", "numeric", formatNumber(row.values[metric.key])));
      const revisions = new Set(
        snapshot.detail.facts
          .filter((fact) => fact.valid_from?.startsWith(String(row.year)) && FINANCIAL_METRICS.some((metric) => metric.key === fact.fact_type))
          .flatMap((fact) => fact.evidence.map((item) => item.source_revision_id))
          .filter((item): item is string => typeof item === "string" && item.length > 0),
      );
      tr.append(el("td", "mono muted", [...revisions].map((item) => shortId(String(item), 7)).join(" · ") || "—"));
      body.append(tr);
    }
    table.append(caption, head, body);
    tableWrap.append(table);
    history.append(tableWrap);
  }
  target.append(history);
  const financialEvidence = snapshot.detail.facts.flatMap((fact) => FINANCIAL_METRICS.some((metric) => metric.key === fact.fact_type) ? fact.evidence : []);
  target.append(evidenceRail(financialEvidence, "Financial evidence", 12));
}

function financialTrendCard(
  key: FinancialMetricKey,
  label: string,
  rows: ReturnType<typeof financialYearRows>,
): HTMLElement {
  const card = el("article", "trend-card");
  const values = rows.map((row) => ({ year: row.year, value: Number(row.values[key]) })).filter((item) => Number.isFinite(item.value));
  const change = numericChangePercent(rows, key);
  card.append(el("span", "eyebrow", label), el("strong", "trend-value", values.length ? formatNumber(values.at(-1)?.value) : "—"));
  card.append(el("small", "muted", "Latest · source unit unspecified"));
  if (change !== null) card.append(badge(`${change >= 0 ? "+" : ""}${formatNumber(change)}% over observed period`, change >= 0 ? "success" : "warning"));
  const chart = el("div", "micro-chart");
  const maximum = Math.max(...values.map((item) => Math.abs(item.value)), 1);
  for (const item of values) {
    const column = el("div", "micro-column");
    const meter = el("meter") as HTMLMeterElement;
    meter.min = 0;
    meter.max = maximum;
    meter.value = Math.abs(item.value);
    meter.title = `${item.year}: ${formatNumber(item.value)}`;
    column.append(meter, el("small", "muted", String(item.year)));
    chart.append(column);
  }
  card.append(chart);
  return card;
}

function renderProcurement(snapshot: CompanySnapshot, target: HTMLElement): void {
  target.append(companyHero(snapshot));
  const summary = relationshipSummary(snapshot.relationships, snapshot.detail.entity_id);
  const stats = el("div", "stat-grid");
  stats.append(
    detailFact("Relationship records", snapshot.relationshipsComplete ? formatNumber(summary.total) : `${formatNumber(summary.total)}+`, `${snapshot.relationshipPages} bounded API pages`),
    detailFact("Public counterparties", formatNumber(summary.uniqueCounterparties), "Distinct promoted entity IDs"),
    detailFact("First observed", formatDate(summary.earliestDate), "Relationship validity date"),
    detailFact("Latest observed", formatDate(summary.latestDate), "Relationship validity date"),
  );
  target.append(stats);
  const notice = relationshipNotice(snapshot);
  if (notice) target.append(notice);

  const activity = panel("SECOP relationship activity", "Exact source-asserted organization links. Contract amounts and legal conclusions are not present in this public read model.");
  const filter = field("Filter loaded relationships", "", "Counterparty, entity ID, date, or evidence label");
  const controls = el("div", "form-row");
  controls.append(filter.parentElement as HTMLElement);
  const output = el("div", "procurement-output");
  filter.addEventListener("input", () => renderProcurementRows(output, snapshot, filter.value));
  activity.append(controls, output);
  target.append(activity);
  renderProcurementRows(output, snapshot, "");
}

function renderProcurementRows(output: HTMLElement, snapshot: CompanySnapshot, filter: string): void {
  clear(output);
  const query = filter.trim().toLocaleLowerCase();
  const sorted = [...snapshot.relationships].sort((left, right) => String(right.valid_from ?? "").localeCompare(String(left.valid_from ?? "")));
  const filtered = sorted.filter((relationship) => {
    const id = counterpartyId(relationship, snapshot.detail.entity_id);
    const name = snapshot.counterparties.get(id)?.preferred_name ?? "";
    const evidence = relationship.evidence.map((item) => item.label).join(" ");
    return !query || `${id} ${name} ${relationship.valid_from ?? ""} ${relationship.valid_to ?? ""} ${relationship.review_status} ${evidence}`.toLocaleLowerCase().includes(query);
  });
  if (!filtered.length) {
    output.append(emptyState(snapshot.relationshipError ? "Procurement relationships are temporarily unavailable." : "No loaded relationship matches this filter."));
    return;
  }
  const tableWrap = el("div", "table-wrap");
  const table = el("table", "data-table");
  const head = el("thead");
  const headRow = el("tr");
  for (const label of ["Counterparty", "Direction", "Valid from", "Valid to", "Review state", "Evidence"]) headRow.append(el("th", undefined, label));
  head.append(headRow);
  const body = el("tbody");
  for (const relationship of filtered.slice(0, procurementVisibleCount)) {
    const id = counterpartyId(relationship, snapshot.detail.entity_id);
    const counterpart = snapshot.counterparties.get(id);
    const tr = el("tr");
    const identity = el("td");
    identity.append(el("strong", undefined, counterpart?.preferred_name ?? shortId(id, 10)), el("small", "muted mono", counterpart ? shortId(id, 7) : "Name not loaded"));
    tr.append(identity);
    tr.append(el("td", undefined, relationship.source_entity_id === snapshot.detail.entity_id ? "Outgoing" : "Incoming"));
    tr.append(el("td", undefined, formatDate(relationship.valid_from)), el("td", undefined, formatDate(relationship.valid_to)));
    const status = el("td");
    status.append(badge(relationship.review_status, "warning"));
    tr.append(status);
    const evidence = el("td");
    const first = relationship.evidence[0];
    evidence.append(el("span", undefined, first?.label ?? "Public source receipt"));
    if (first?.source_revision_id) evidence.append(el("small", "muted mono", shortId(first.source_revision_id, 7)));
    safeLink(evidence, first?.uri, "Open");
    tr.append(evidence);
    body.append(tr);
  }
  table.append(head, body);
  tableWrap.append(table);
  output.append(el("p", "result-meta", `Showing ${formatNumber(Math.min(procurementVisibleCount, filtered.length))} of ${formatNumber(filtered.length)} loaded relationships.`), tableWrap);
  if (filtered.length > procurementVisibleCount) output.append(button("Show 40 more", () => {
    procurementVisibleCount += 40;
    renderProcurementRows(output, snapshot, filter);
  }));
}

function relationshipCompactRow(relationship: Relationship, snapshot: CompanySnapshot): HTMLElement {
  const id = counterpartyId(relationship, snapshot.detail.entity_id);
  const counterpart = snapshot.counterparties.get(id);
  const row = el("div", "compact-row");
  const copy = el("div");
  copy.append(el("strong", undefined, counterpart?.preferred_name ?? shortId(id, 9)), el("small", "muted", `${formatDate(relationship.valid_from)} · ${humanizeStatus(relationship.review_status)}`));
  row.append(copy, badge(relationship.source_entity_id === snapshot.detail.entity_id ? "outgoing" : "incoming"));
  return row;
}

function groupedRelationships(snapshot: CompanySnapshot): Array<{ id: string; count: number; earliest: string | null; latest: string | null; evidence: number }> {
  const groups = new Map<string, { id: string; count: number; dates: string[]; evidence: number }>();
  for (const relationship of snapshot.relationships) {
    const id = counterpartyId(relationship, snapshot.detail.entity_id);
    const group = groups.get(id) ?? { id, count: 0, dates: [], evidence: 0 };
    group.count += 1;
    group.evidence += relationship.evidence.length;
    if (relationship.valid_from) group.dates.push(relationship.valid_from);
    if (relationship.valid_to) group.dates.push(relationship.valid_to);
    groups.set(id, group);
  }
  return [...groups.values()].map((group) => {
    group.dates.sort();
    return { id: group.id, count: group.count, earliest: group.dates[0] ?? null, latest: group.dates.at(-1) ?? null, evidence: group.evidence };
  }).sort((left, right) => right.count - left.count || left.id.localeCompare(right.id));
}

function renderRelationships(snapshot: CompanySnapshot, target: HTMLElement): void {
  target.append(companyHero(snapshot));
  const groups = groupedRelationships(snapshot);
  const mapPanel = panel("Relationship map", "The center is the selected company. Nodes are the most frequently observed public counterparties; every edge remains source asserted.");
  const map = el("div", "relationship-map");
  const center = el("div", "graph-node graph-node-center");
  center.append(el("strong", undefined, snapshot.detail.preferred_name), el("small", "muted", "Selected organization"));
  map.append(center);
  for (const group of groups.slice(0, 10)) {
    const node = el("div", "graph-node");
    node.append(el("strong", undefined, snapshot.counterparties.get(group.id)?.preferred_name ?? shortId(group.id, 8)), el("small", "muted", `${formatNumber(group.count)} relationship${group.count === 1 ? "" : "s"}`));
    map.append(node);
  }
  if (!groups.length) map.append(emptyState(snapshot.relationshipError ? "Relationship graph unavailable." : "No promoted edges were returned."));
  mapPanel.append(map);
  target.append(mapPanel);
  const notice = relationshipNotice(snapshot);
  if (notice) target.append(notice);

  const list = panel("Counterparty clusters", `${formatNumber(groups.length)} distinct public endpoints in the loaded graph.`);
  const tableWrap = el("div", "table-wrap");
  const table = el("table", "data-table");
  const head = el("thead");
  const headRow = el("tr");
  for (const label of ["Counterparty", "Relationships", "Observed period", "Evidence receipts", "Identity state"]) headRow.append(el("th", undefined, label));
  head.append(headRow);
  const body = el("tbody");
  for (const group of groups) {
    const detail = snapshot.counterparties.get(group.id);
    const row = el("tr");
    const name = el("td");
    name.append(el("strong", undefined, detail?.preferred_name ?? shortId(group.id, 10)), el("small", "muted mono", shortId(group.id, 7)));
    row.append(name, el("td", "numeric", formatNumber(group.count)), el("td", undefined, `${formatDate(group.earliest)} → ${formatDate(group.latest)}`), el("td", "numeric", formatNumber(group.evidence)));
    const state = el("td");
    state.append(badge(detail ? "promoted endpoint" : "ID-only endpoint", detail ? "success" : "neutral"));
    row.append(state);
    body.append(row);
  }
  table.append(head, body);
  tableWrap.append(table);
  list.append(tableWrap);
  target.append(list);
}

async function renderSources(snapshot: CompanySnapshot, target: HTMLElement, client: PublicApiClient): Promise<void> {
  target.append(companyHero(snapshot));
  const coverage = panel("Source activation matrix", "Coverage is explicit. A source marked “not connected” was not searched and cannot support an absence conclusion.");
  const grid = el("div", "coverage-grid");
  for (const item of coverageForSnapshot(snapshot)) {
    const card = el("article", "coverage-card");
    card.append(el("h3", undefined, item.title), badge(item.status, item.tone), el("p", "muted", item.description));
    grid.append(card);
  }
  coverage.append(grid);
  target.append(coverage);

  const limitations = panel("Unconnected screening families", "These gaps are product scope, not negative results.");
  const gapGrid = el("div", "gap-grid");
  for (const [name, status, note] of [
    ["Sanctions & restrictive lists", "not connected", "No domestic or international restrictive-list conclusion."],
    ["Judicial & disciplinary records", "not connected", "No court, Procuraduría, Contraloría, or police conclusion."],
    ["PEP & natural-person screening", "disabled", "This public pilot exposes legal entities only."],
    ["Continuous monitoring & alerts", "not activated", "This is a current dossier, not ongoing surveillance."],
  ] as const) {
    const card = el("article", "gap-card");
    card.append(el("strong", undefined, name), badge(status, "warning"), el("p", "muted", note));
    gapGrid.append(card);
  }
  limitations.append(gapGrid);
  target.append(limitations);

  const assets = panel("Promoted source assets", "Live catalog contracts for the entity-profile sources.");
  const assetGrid = el("div", "source-assets");
  assetGrid.append(skeleton("Loading source contracts…"));
  assets.append(assetGrid);
  target.append(assets);
  const results = await Promise.allSettled(snapshot.detail.source_asset_ids.map((assetId) => client.catalogGetAsset<AssetDetail>(assetId, requestOptions("public_catalog_pilot"))));
  if (assetGrid.isConnected) {
    clear(assetGrid);
    for (const result of results) {
      if (result.status === "rejected") {
        assetGrid.append(errorPanel(result.reason));
        continue;
      }
      const asset = result.value;
      const card = el("article", "source-card");
      card.append(el("span", "eyebrow mono", shortId(asset.asset.asset_id, 10)), el("h3", undefined, asset.asset.title));
      card.append(el("p", "muted", `${asset.asset.publisher_name ?? "Publisher unreported"} · ${asset.asset.resource_kind}`));
      const tags = el("div", "tags");
      tags.append(badge(asset.asset.status, toneForStatus(asset.asset.status)), badge(asset.asset.access_class), badge(asset.current_revision ? "revision pinned" : "revision missing", asset.current_revision ? "success" : "warning"));
      card.append(tags, el("small", "muted", `${formatNumber(asset.schema.length)} schema fields · ${formatNumber(asset.quality_results.length)} quality checks`));
      safeLink(card, asset.asset.canonical_url, "Open producer page");
      assetGrid.append(card);
    }
  }
  target.append(evidenceRail(collectEvidence(snapshot), "Dossier evidence index", 30));
}

function collectEvidence(snapshot: CompanySnapshot): EvidenceRef[] {
  const evidence = [
    ...snapshot.detail.evidence,
    ...snapshot.detail.identifiers.flatMap((identifier) => identifier.evidence),
    ...snapshot.detail.facts.flatMap((fact) => fact.evidence),
    ...snapshot.relationships.flatMap((relationship) => relationship.evidence),
  ];
  return [...new Map(evidence.map((item) => [item.evidence_id, item])).values()];
}

function renderDossier(snapshot: CompanySnapshot, target: HTMLElement): void {
  target.append(companyHero(snapshot));
  const actions = el("div", "dossier-actions");
  actions.append(button("Print / save PDF", () => window.print(), "button button-primary"));
  actions.append(button("Download evidence JSON", () => downloadDossier(snapshot)));
  target.append(actions);

  const scope = panel("Review scope", "Generated from the currently promoted, public, redacted read model.", "panel dossier-section");
  const relationships = relationshipSummary(snapshot.relationships, snapshot.detail.entity_id);
  const rows = financialYearRows(snapshot.detail.facts);
  scope.append(el("p", undefined, `${snapshot.detail.preferred_name} is represented as a ${humanizeStatus(snapshot.detail.entity_type).toLocaleLowerCase()} with ${snapshot.detail.identifiers.length} masked public identifier, ${rows.length} financial years, and ${relationships.total}${snapshot.relationshipsComplete ? "" : "+"} source-asserted procurement relationships across ${relationships.uniqueCounterparties} public counterparties.`));
  scope.append(el("p", "muted", `Dossier generated ${formatTimestamp(new Date().toISOString())} · source state updated ${formatTimestamp(snapshot.detail.updated_at)}.`));
  target.append(scope);

  const observed = panel("Observed facts", "These are source observations, not adjudicated findings.", "panel dossier-section");
  const list = el("ul", "finding-list");
  list.append(el("li", undefined, `Latest reported domicile: ${String(latestFactValue(snapshot.detail.facts, "domicile_city") ?? "unreported")}, ${String(latestFactValue(snapshot.detail.facts, "domicile_department") ?? "unreported")}.`));
  list.append(el("li", undefined, `Latest reported macrosector: ${String(latestFactValue(snapshot.detail.facts, "macrosector") ?? "unreported")}.`));
  for (const metric of FINANCIAL_METRICS) {
    const change = numericChangePercent(rows, metric.key);
    if (change !== null) list.append(el("li", undefined, `${metric.label} changed ${change >= 0 ? "+" : ""}${formatNumber(change)}% from the first to the last observed year; the source unit is unspecified.`));
  }
  list.append(el("li", undefined, `${relationships.total}${snapshot.relationshipsComplete ? "" : "+"} SECOP relationship records were loaded for the bounded materialization period.`));
  observed.append(list);
  target.append(observed);

  const conclusion = panel("Review conclusion", "Fail-closed output: CPDI does not convert incomplete public-source coverage into a pass/fail score.", "panel dossier-section");
  conclusion.append(el("div", "conclusion-box", "No compliance clearance can be issued from this dossier. Sanctions, judicial, disciplinary, PEP, beneficial-ownership, and continuous-monitoring sources are not connected in this release. A human reviewer must verify source receipts and request the missing searches before any decision."));
  target.append(conclusion, evidenceRail(collectEvidence(snapshot), "Evidence appendix", 40));
}

function downloadDossier(snapshot: CompanySnapshot): void {
  const payload = {
    schema: "cpdi.public-company-dossier.v1",
    generated_at: new Date().toISOString(),
    release_id: runtime.releaseId,
    scope: "public_redacted_source_asserted_review",
    subject: {
      entity_id: snapshot.detail.entity_id,
      preferred_name: snapshot.detail.preferred_name,
      entity_type: snapshot.detail.entity_type,
      status: snapshot.detail.status,
      identifiers: snapshot.detail.identifiers.map(({ scheme, value_masked, verified }) => ({ scheme, value_masked, verified })),
      names: snapshot.detail.names,
      facts: snapshot.detail.facts,
      source_asset_ids: snapshot.detail.source_asset_ids,
      warnings: snapshot.detail.warnings,
    },
    relationships: snapshot.relationships,
    relationships_complete: snapshot.relationshipsComplete,
    limitations: [
      "not_a_compliance_clearance",
      "sanctions_not_connected",
      "judicial_and_disciplinary_sources_not_connected",
      "natural_person_screening_disabled",
      "financial_source_unit_unspecified",
    ],
  };
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const link = el("a") as HTMLAnchorElement;
  link.href = url;
  link.download = `cpdi-${snapshot.detail.entity_id}-dossier.json`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function renderCatalog(root: HTMLElement): Promise<void> {
  const intro = panel("Colombian public-data catalog", "Search the normalized metadata inventory. This view does not download raw rows.");
  const coverage = el("div", "catalog-coverage");
  coverage.append(skeleton("Loading catalog coverage…"));
  intro.append(coverage);
  const input = field("Dataset, publisher, or topic", "DANE", "DANE, SECOP, SIPSA, ICDE, IDEAM…");
  const form = el("form", "form-row");
  const results = el("div", "catalog-results");
  const run = () => void loadCatalog(input.value, results);
  form.addEventListener("submit", (event) => { event.preventDefault(); run(); });
  form.append(input.parentElement as HTMLElement, submitButton("Search catalog"));
  const topics = el("div", "topic-buttons");
  for (const topic of ["DANE", "SECOP", "SIPSA", "ICDE", "IDEAM", "Banco de la República"]) topics.append(button(topic, () => { input.value = topic; run(); }, "button button-chip"));
  intro.append(form, topics);
  root.append(intro, results);
  const client = requireApi(coverage);
  if (!client) return;
  const coverageRequest = client.catalogCoverage<CoverageResult>({}, requestOptions("public_catalog_pilot"));
  const [coverageResult] = await Promise.allSettled([coverageRequest, loadCatalog(input.value, results)]);
  if (coverage.isConnected) {
    clear(coverage);
    if (coverageResult.status === "rejected") coverage.append(errorPanel(coverageResult.reason));
    else {
      const totals = coverageResult.value.totals;
      const grid = el("div", "stat-grid catalog-stat-grid");
      grid.append(
        detailFact("Discovered", formatNumber(totals.discovered)),
        detailFact("Classified", formatNumber(totals.classified)),
        detailFact("Inaccessible", formatNumber(totals.inaccessible)),
        detailFact("Unresolved", formatNumber(totals.unresolved)),
      );
      coverage.append(grid);
      if (coverageResult.value.warnings?.length) coverage.append(el("p", "warning-text", coverageResult.value.warnings.join(" · ")));
    }
  }
}

async function loadCatalog(query: string, output: HTMLElement): Promise<void> {
  const normalized = query.trim();
  clear(output);
  if (!normalized) {
    output.append(emptyState("Enter a dataset, publisher, or subject."));
    return;
  }
  output.append(skeleton("Searching normalized metadata…"));
  const client = requireApi(output);
  if (!client) return;
  try {
    const result = await client.catalogSearch<CatalogResult>({ query: normalized, limit: 24 }, requestOptions("public_catalog_pilot"));
    if (!output.isConnected) return;
    clear(output);
    output.append(el("p", "result-meta", `${formatNumber(result.total_estimate)} matching assets estimated · showing ${formatNumber(result.items.length)}.`));
    if (!result.items.length) output.append(emptyState("No catalog asset matched this query."));
    const grid = el("div", "catalog-grid");
    for (const item of result.items) grid.append(catalogCard(item, output));
    output.append(grid);
  } catch (error) {
    if (!output.isConnected) return;
    clear(output);
    output.append(errorPanel(error, () => void loadCatalog(normalized, output)));
  }
}

function catalogCard(item: CatalogItem, root: HTMLElement): HTMLElement {
  const card = el("article", "catalog-card");
  card.append(el("span", "eyebrow mono", shortId(item.asset_id, 9)), el("h3", undefined, item.title));
  card.append(el("p", "muted", `${item.publisher_name ?? "Publisher unreported"} · ${item.resource_kind}`));
  const tags = el("div", "tags");
  tags.append(badge(item.status, toneForStatus(item.status)), badge(item.access_class), badge(item.current_revision_id ? "revision pinned" : "no revision", item.current_revision_id ? "success" : "warning"));
  card.append(tags, button("Inspect metadata", () => void loadCatalogDetail(item.asset_id, root)));
  return card;
}

async function loadCatalogDetail(assetId: string, root: HTMLElement): Promise<void> {
  root.querySelector(".catalog-detail")?.remove();
  const detail = panel("Asset contract", "Schema, revision, quality state, and evidence only—no raw row download.", "panel catalog-detail");
  detail.append(skeleton());
  root.prepend(detail);
  detail.scrollIntoView({ behavior: "smooth", block: "start" });
  const client = requireApi(detail);
  if (!client) return;
  try {
    const [asset, revisions] = await Promise.all([
      client.catalogGetAsset<AssetDetail>(assetId, requestOptions("public_catalog_pilot")),
      client.catalogGetRevisions<Page<Revision>>(assetId, { limit: 20 }, requestOptions("public_catalog_pilot")),
    ]);
    if (!detail.isConnected) return;
    clear(detail);
    const close = button("Close", () => detail.remove());
    const heading = el("div", "panel-heading");
    const copy = el("div");
    copy.append(el("span", "eyebrow mono", asset.asset.asset_id), el("h2", "panel-title", asset.asset.title), el("p", "panel-subtitle", `${asset.asset.publisher_name ?? "Publisher unreported"} · ${asset.asset.source_system_id}`));
    heading.append(copy, close);
    detail.append(heading);
    const facts = el("div", "stat-grid");
    facts.append(
      detailFact("Current revision", asset.current_revision ? shortId(asset.current_revision.revision_id, 10) : "Missing"),
      detailFact("Schema fields", formatNumber(asset.schema.length)),
      detailFact("Quality checks", formatNumber(asset.quality_results.length)),
      detailFact("Revision history", formatNumber(revisions.items.length)),
    );
    detail.append(facts);
    const fields = el("div", "field-chips");
    for (const column of asset.schema.slice(0, 30)) fields.append(badge(`${column.name} · ${column.logical_type}`));
    detail.append(fields);
    if (asset.warnings.length) detail.append(el("p", "warning-text", asset.warnings.join(" · ")));
    safeLink(detail, asset.asset.canonical_url, "Open producer page");
    detail.append(evidenceRail(asset.evidence, "Asset evidence", 12));
  } catch (error) {
    clear(detail);
    detail.append(errorPanel(error, () => void loadCatalogDetail(assetId, root)));
  }
}

function boot(): void {
  if (runtime.apiBaseUrl && runtime.releaseId && !runtime.apiBaseUrl.startsWith("__")) {
    try {
      api = new PublicApiClient({
        baseUrl: runtime.apiBaseUrl,
        releaseId: runtime.releaseId,
        tokenProvider: () => null,
        fetch: createPilotFetch(runtime.apiBaseUrl, window.location.origin),
      });
    } catch (error) {
      console.error("CPDI client configuration rejected", error);
    }
  }
  renderShell();
}

boot();
