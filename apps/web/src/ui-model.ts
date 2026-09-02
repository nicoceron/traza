export type ResultRow = Record<string, unknown>;

export interface CompanyCoverageFact {
  fact_type: string;
  value: unknown;
}

export interface CompanyCoverageRelationship {
  relationship_type: string;
  evidence: unknown[];
}

export interface CompanyCoverageCard {
  title: string;
  status: string;
  tone: "success" | "neutral" | "warning";
  description: string;
}

export interface EntityFactLike {
  fact_id: string;
  fact_type: string;
  value: unknown;
  valid_from?: string | null;
  valid_to?: string | null;
  assertion_type: string;
  evidence: unknown[];
}

export interface RelationshipLike {
  relationship_id: string;
  relationship_type: string;
  source_entity_id: string;
  target_entity_id: string;
  source_entity_name?: string | null;
  target_entity_name?: string | null;
  valid_from?: string | null;
  valid_to?: string | null;
  review_status: string;
  evidence: unknown[];
}

export const FINANCIAL_METRICS = [
  { key: "operating_revenue", label: "Operating revenue" },
  { key: "total_assets", label: "Total assets" },
  { key: "total_liabilities", label: "Total liabilities" },
  { key: "total_equity", label: "Total equity" },
  { key: "profit_loss", label: "Profit / loss" },
] as const;

export type FinancialMetricKey = typeof FINANCIAL_METRICS[number]["key"];

export interface FinancialYearRow {
  year: number;
  values: Partial<Record<FinancialMetricKey, unknown>>;
  facts: Partial<Record<FinancialMetricKey, EntityFactLike>>;
}

export interface RelationshipSummary {
  total: number;
  uniqueCounterparties: number;
  earliestDate: string | null;
  latestDate: string | null;
}

// Canonical IDs from the reviewed Company 360 activation contract. They are
// evidence boundaries, not classifications inferred from source titles.
const COMPANY_PROFILE_ASSET_ID = "ast_f2a2edd78728dab80274b65d4bea7ccf";
const PROVIDER_REGISTRY_ASSET_ID = "ast_39ec3b73d3689d6cde9c9bbbaa4a7d5a";
const PROVIDER_REGISTRY_ROLE = "procurement_provider_registry";
const PROCUREMENT_RELATIONSHIP_TYPE = "SOURCE_PROCUREMENT_COUNTERPARTY";

export function companyCoverageCards(
  sourceAssetIds: string[],
  facts: CompanyCoverageFact[],
  relationships: CompanyCoverageRelationship[],
): CompanyCoverageCard[] {
  const assets = new Set(sourceAssetIds);
  const providerRegistryObserved = assets.has(PROVIDER_REGISTRY_ASSET_ID) && facts.some(
    (fact) => fact.fact_type === "source_role" && fact.value === PROVIDER_REGISTRY_ROLE,
  );
  const procurementObserved = relationships.some(
    (relationship) => relationship.relationship_type === PROCUREMENT_RELATIONSHIP_TYPE
      && relationship.evidence.length > 0,
  );

  return [
    assets.has(COMPANY_PROFILE_ASSET_ID)
      ? {
        title: "Supersoc financial profile",
        status: "evidence present",
        tone: "success",
        description: "A promoted Supersociedades company-profile receipt is attached to this entity. Inspect the receipt before using any financial fact.",
      }
      : {
        title: "Supersoc financial profile",
        status: "not observed",
        tone: "neutral",
        description: "No Supersociedades profile receipt is attached to this promoted entity. This bounded absence is not proof that no official record exists.",
      },
    providerRegistryObserved
      ? {
        title: "SECOP provider identity",
        status: "identity evidence present",
        tone: "success",
        description: "The promoted record contains an exact public-identifier bridge from the SECOP provider registry. It remains source-asserted and under review.",
      }
      : {
        title: "SECOP provider identity",
        status: "not observed",
        tone: "neutral",
        description: "No exact SECOP provider-registry bridge is attached to this entity. Name-only matching is not treated as identity evidence.",
      },
    procurementObserved
      ? {
        title: "SECOP contracts / processes",
        status: "relationship evidence present",
        tone: "success",
        description: "At least one promoted procurement relationship has a source receipt. Each relationship still requires analyst review.",
      }
      : {
        title: "SECOP contracts / processes",
        status: "not observed in bounded period",
        tone: "neutral",
        description: "No SECOP contract relationship was returned for this entity in the materialized request period. Absence is not proof of no contracting.",
      },
    {
      title: "Sanctions / official lists",
      status: "not connected",
      tone: "warning",
      description: "No sanctions or restrictive-list source is active in this release, so this view cannot provide a sanctions-screening conclusion.",
    },
  ];
}

export function financialYearRows(facts: EntityFactLike[]): FinancialYearRow[] {
  const metricKeys = new Set<string>(FINANCIAL_METRICS.map((metric) => metric.key));
  const rows = new Map<number, FinancialYearRow>();
  for (const fact of facts) {
    if (!metricKeys.has(fact.fact_type)) continue;
    const rawYear = fact.valid_from?.slice(0, 4) ?? "";
    const year = Number(rawYear);
    if (!Number.isInteger(year) || year < 1900 || year > 2200) continue;
    const row = rows.get(year) ?? { year, values: {}, facts: {} };
    const key = fact.fact_type as FinancialMetricKey;
    row.values[key] = fact.value;
    row.facts[key] = fact;
    rows.set(year, row);
  }
  return [...rows.values()].sort((left, right) => left.year - right.year);
}

export function latestFactValue(facts: EntityFactLike[], factType: string): unknown {
  const candidates = facts
    .filter((fact) => fact.fact_type === factType)
    .sort((left, right) => String(right.valid_from ?? "").localeCompare(String(left.valid_from ?? "")));
  return candidates[0]?.value;
}

export function numericChangePercent(rows: FinancialYearRow[], key: FinancialMetricKey): number | null {
  const values = rows
    .map((row) => row.values[key])
    .map((value) => typeof value === "number" ? value : Number(value))
    .filter((value) => Number.isFinite(value));
  const first = values[0];
  const last = values.at(-1);
  if (first === undefined || last === undefined || first === 0 || values.length < 2) return null;
  return ((last - first) / Math.abs(first)) * 100;
}

export function counterpartyId(relationship: RelationshipLike, subjectEntityId: string): string {
  return relationship.source_entity_id === subjectEntityId
    ? relationship.target_entity_id
    : relationship.source_entity_id;
}

export function counterpartyName(
  relationship: RelationshipLike,
  subjectEntityId: string,
): string | null {
  const value = relationship.source_entity_id === subjectEntityId
    ? relationship.target_entity_name
    : relationship.source_entity_name;
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

export function relationshipSummary(
  relationships: RelationshipLike[],
  subjectEntityId: string,
): RelationshipSummary {
  const dates = relationships
    .flatMap((relationship) => [relationship.valid_from, relationship.valid_to])
    .filter((value): value is string => typeof value === "string" && value.length >= 10)
    .sort();
  return {
    total: relationships.length,
    uniqueCounterparties: new Set(
      relationships.map((relationship) => counterpartyId(relationship, subjectEntityId)),
    ).size,
    earliestDate: dates[0] ?? null,
    latestDate: dates.at(-1) ?? null,
  };
}

export function shortId(value: string, visible = 8): string {
  if (value.length <= visible * 2 + 1) return value;
  return `${value.slice(0, visible)}…${value.slice(-visible)}`;
}

export function formatNumber(value: unknown): string {
  if (typeof value === "number" && Number.isFinite(value)) return new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 }).format(value);
  if (typeof value === "string" && value.trim() !== "" && Number.isFinite(Number(value))) {
    return new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 }).format(Number(value));
  }
  return value === null || value === undefined || value === "" ? "—" : String(value);
}

export function metricDomain(value: string): "GDP / activity" | "Labor" | "SIPSA" | "CENU" | "SECOP" | "BanRep macro" | "DIAN trade" | "Population" | "Regional demand" | "Other" {
  const text = value.toLowerCase();
  if (/gdp|pib|activity|economic/.test(text)) return "GDP / activity";
  if (/labor|labour|empleo|geih|unemployment|desempleo/.test(text)) return "Labor";
  if (/sipsa|agricultural|wholesale|food price|abastecimiento/.test(text)) return "SIPSA";
  if (/cenu|census|censo/.test(text)) return "CENU";
  if (/secop|procurement|contract|contrat/.test(text)) return "SECOP";
  if (/banrep|macro|interest|inflation|monetary|ipc/.test(text)) return "BanRep macro";
  if (/dian|trade|export|import|aduan/.test(text)) return "DIAN trade";
  if (/population|población|poblacion|demograph/.test(text)) return "Population";
  if (/demand|consumption|regional/.test(text)) return "Regional demand";
  return "Other";
}

export function statusFromRows(rows: ResultRow[]): "provisional" | "suppressed" | "available" | "empty" {
  if (rows.length === 0) return "empty";
  const values = rows.flatMap((row) => Object.values(row).map((value) => String(value ?? "").toLowerCase()));
  if (values.some((value) => /suppress|confidential|redacted|masked/.test(value))) return "suppressed";
  if (values.some((value) => /provisional|preliminary|estimate|estimado/.test(value))) return "provisional";
  return "available";
}

export function errorKind(status: number): "auth" | "forbidden" | "degraded" | "failure" {
  if (status === 401) return "auth";
  if (status === 403) return "forbidden";
  if (status === 503 || status === 429 || status >= 500) return "degraded";
  return "failure";
}

export function humanizeStatus(value: unknown): string {
  return String(value ?? "unknown").replace(/[_-]+/g, " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}
