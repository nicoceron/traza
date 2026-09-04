import type { CatalogItem, Relationship } from "./models";
import { counterpartyId, counterpartyName } from "./ui-model";

export type InvestigationDomain =
  | "company"
  | "procurement"
  | "territory"
  | "labor"
  | "prices"
  | "trade"
  | "compliance"
  | "general";

export interface InvestigationPlan {
  domains: InvestigationDomain[];
  sourceQueries: string[];
  steps: string[];
  limitations: string[];
}

const DOMAIN_RULES: Array<{
  domain: InvestigationDomain;
  pattern: RegExp;
  sourceQuery: string;
  step: string;
}> = [
  {
    domain: "company",
    pattern: /empresa|compañ[ií]a|sociedad|nit|ingresos|activos|financier/i,
    sourceQuery: "Superintendencia de Sociedades",
    step: "Resolver la identidad jurídica y separar coincidencias por nombre de identificadores verificables.",
  },
  {
    domain: "procurement",
    pattern: /contrat|secop|proveedor|compras? p[uú]blicas?|licitaci[oó]n/i,
    sourceQuery: "SECOP",
    step: "Recuperar actividad contractual acotada, contrapartes y concentración de contratación.",
  },
  {
    domain: "territory",
    pattern: /departamento|municipio|regi[oó]n|territor|mercado|demanda|pib|econom[ií]a/i,
    sourceQuery: "DANE PIB departamental",
    step: "Fijar DIVIPOLA, periodo y comparadores antes de calcular señales territoriales.",
  },
  {
    domain: "labor",
    pattern: /empleo|desempleo|laboral|ocupaci[oó]n|geih/i,
    sourceQuery: "DANE GEIH",
    step: "Comparar participación, ocupación y desempleo sin confundir el total nacional con estimaciones departamentales.",
  },
  {
    domain: "prices",
    pattern: /precio|alimento|mayorista|sipsa|producto agr[ií]cola/i,
    sourceQuery: "SIPSA",
    step: "Comparar el mismo producto y mercado; no mezclar precios con unidades incompatibles.",
  },
  {
    domain: "trade",
    pattern: /import|export|comercio exterior|aduana|dian/i,
    sourceQuery: "DIAN comercio exterior",
    step: "Vincular producto, periodo y territorio a series de comercio exterior verificables.",
  },
  {
    domain: "compliance",
    pattern: /sanci[oó]n|pep|lavado|riesgo|cumplimiento|judicial|disciplinar|fiscal/i,
    sourceQuery: "sanciones listas restrictivas Colombia",
    step: "Consultar fuentes oficiales conectadas y enviar coincidencias ambiguas a revisión humana.",
  },
];

export function buildInvestigationPlan(question: string): InvestigationPlan {
  const normalized = question.trim();
  const matches = DOMAIN_RULES.filter((rule) => rule.pattern.test(normalized));
  const selected = matches.length ? matches : [{
    domain: "general" as const,
    sourceQuery: normalized.slice(0, 120),
    step: "Descubrir fuentes candidatas y definir sujeto, geografía, periodo y decisión antes de consultar datos.",
  }];
  return {
    domains: [...new Set(selected.map((item) => item.domain))],
    sourceQueries: [...new Set(selected.map((item) => item.sourceQuery))].slice(0, 4),
    steps: [
      ...selected.map((item) => item.step),
      "Conservar recibos, filtros, revisiones y advertencias junto a cada resultado.",
      "Producir una conclusión revisable; eliminar únicamente el espacio temporal de cálculo.",
    ],
    limitations: [
      "El descubrimiento de fuentes no demuestra que una afirmación sea verdadera.",
      "Las familias no conectadas se reportan como no consultadas, nunca como resultado negativo.",
    ],
  };
}

export function deduplicateCatalogItems(groups: CatalogItem[][]): CatalogItem[] {
  const items = new Map<string, CatalogItem>();
  for (const item of groups.flat()) items.set(item.asset_id, item);
  return [...items.values()];
}

export interface RelationshipCluster {
  counterpartyId: string;
  counterpartyName: string;
  relationshipCount: number;
  evidenceCount: number;
  earliestDate: string | null;
  latestDate: string | null;
  reviewStatuses: string[];
}

export function relationshipClusters(
  relationships: Relationship[],
  subjectEntityId: string,
): RelationshipCluster[] {
  const clusters = new Map<string, {
    name: string;
    relationships: Relationship[];
  }>();
  for (const relationship of relationships) {
    const id = counterpartyId(relationship, subjectEntityId);
    const cluster = clusters.get(id) ?? {
      name: counterpartyName(relationship, subjectEntityId) ?? id,
      relationships: [],
    };
    cluster.relationships.push(relationship);
    clusters.set(id, cluster);
  }
  return [...clusters.entries()].map(([id, cluster]) => {
    const dates = cluster.relationships
      .flatMap((relationship) => [relationship.valid_from, relationship.valid_to])
      .filter((value): value is string => typeof value === "string" && value.length >= 10)
      .sort();
    return {
      counterpartyId: id,
      counterpartyName: cluster.name,
      relationshipCount: cluster.relationships.length,
      evidenceCount: cluster.relationships.reduce((total, relationship) => total + relationship.evidence.length, 0),
      earliestDate: dates[0] ?? null,
      latestDate: dates.at(-1) ?? null,
      reviewStatuses: [...new Set(cluster.relationships.map((relationship) => relationship.review_status))],
    };
  }).sort((left, right) => right.relationshipCount - left.relationshipCount || left.counterpartyName.localeCompare(right.counterpartyName));
}
