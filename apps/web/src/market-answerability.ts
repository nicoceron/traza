import { z } from "zod";
import { buyerChannelSchema, type BuyerCommercialContext } from "./buyer-intent";
import { canonicalHash } from "./opportunities";
import { publicJsonRead } from "./public-json";
import { publishedFamilies } from "./published-families";

// Server-owned answerability (cpdi_contracts.market_answerability). The browser validates the
// sealed catalog and resolves a private industry declaration locally by exact code lookup:
// the declaration never enters a public query, cache or URL.
const digest = z.string().regex(/^[a-f0-9]{64}$/);
const text = z.string().min(1).max(2000);
const day = z.string().regex(/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/);
const code = z.string().regex(/^(?:[A-U]|[0-9]{2,4})$/);
const slug = z.string().regex(/^[a-z0-9][a-z0-9.-]{0,79}$/);
const relationId = z.string().regex(/^ciiu-[0-9A-U]{1,4}--[a-z]+-[A-Za-z0-9+-]{1,40}$/);
const targetCode = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9+-]{0,39}$/);
export const evidenceClasses = ["published_procurement", "published_incidence", "published_expenditure", "population_economic_context", "sector_activity", "customer_measurement", "scenario"] as const;
export const cellStatuses = ["answerable", "context_only", "scenario_only", "not_connected", "not_applicable", "prohibited"] as const;
export const answerabilityRoutes = ["customers_procurement", "published_consumer_builder", "markets_territory_profile", "markets_sector_recipes", "company_lookup", "scenarios"] as const;
export const verdicts = ["answerable", "routed_to_published_consumer", "not_answerable_with_current_sources"] as const;
export const populations = ["public_entities", "households", "persons", "registered_companies", "micro_businesses", "territory"] as const;
const level = z.enum(["section", "division", "group", "class"]);
const relation = z.enum(["exact", "broader", "narrower", "related"]);
const review = z.enum(["reviewed", "pending_review", "rejected"]);
const targetScheme = z.enum(["DANE-PIB-ACTIVIDAD", "CPDI-PAQUETE-SECTORIAL", "UNSPSC"]);
const basis = z.enum(["official_grouping", "pack_scope", "roadmap_proposal", "same_activity_domain"]);
const nodeSchema = z.strictObject({ level, code, label: text, parent: code.nullable() });
const matchSchema = z.strictObject({ relation_id: relationId, target_scheme: targetScheme, target_code: targetCode, target_label: text, relation, status: review, basis, via_level: level, via_code: code, selects_pack: z.boolean(), authorizes_join: z.boolean() });
const packSchema = z.strictObject({ code: slug, label: text, executable: z.boolean(), recipe_id: z.enum(["tourism-register", "crop-supply"]).nullable(), source_ids: z.array(text), scope: text, limitations: z.array(text).min(1).max(5), evidence_ids: z.array(slug).min(1).max(5) });
const crosswalkSchema = z.strictObject({
  schema_version: z.literal("industry-crosswalk/1"), crosswalk_version: z.literal("ciiu-rev4ac2022-cpdi/1"), reviewed_on: day,
  source: z.strictObject({ scheme: z.literal("CIIU"), version: z.literal("Rev. 4 A.C. 2022"), title: text, publisher: z.literal("DANE"), evidence_id: slug, counts: z.record(level, z.number().int().positive()) }),
  target_schemes: z.array(z.strictObject({ scheme: targetScheme, version: text, title: text })).length(3),
  targets: z.array(z.strictObject({ scheme: z.enum(["DANE-PIB-ACTIVIDAD", "UNSPSC"]), code: targetCode, label: text })).max(200),
  packs: z.array(packSchema).max(50), nodes: z.array(nodeSchema).max(2000),
  relations: z.array(z.strictObject({ relation_id: relationId, source_level: level, source_code: code, target_scheme: targetScheme, target_code: targetCode, relation, status: review, basis, evidence_ids: z.array(slug).min(1).max(5), note: z.string().max(500) })).max(500),
  unmapped: z.array(z.strictObject({ source_level: level, source_code: code, target_scheme: targetScheme, reason: text })).max(50),
  evidence: z.array(z.strictObject({ evidence_id: slug, kind: z.enum(["official_document", "retained_artifact", "official_index", "repository_document"]), title: text, locator: text, sha256: digest.nullable(), observed_on: day, quotes: z.array(text).min(1).max(5) })).max(50),
  sha256: digest,
});
export const cellSchema = z.strictObject({ buyer_channel: buyerChannelSchema, evidence_class: z.enum(evidenceClasses), status: z.enum(cellStatuses), statement: text, routes: z.array(z.enum(answerabilityRoutes)).max(3), source_ids: z.array(text).max(6), survey_families: z.array(z.enum(publishedFamilies)).max(9) });
const channelSchema = z.strictObject({ buyer_channel: buyerChannelSchema, verdict: z.enum(verdicts), summary: text, reason: z.string().max(1000), cells: z.array(cellSchema).length(7) });
export const catalogSchema = z.strictObject({
  schema_version: z.literal("market-answerability/1"),
  evidence_classes: z.array(z.strictObject({ evidence_class: z.enum(evidenceClasses), label: text, permitted: text, prohibited: text })).length(7),
  populations: z.array(z.strictObject({ population: z.enum(populations), label: text, buyer_channel: buyerChannelSchema.nullable() })).length(6),
  channels: z.array(channelSchema).length(3),
  industry: z.strictObject({ crosswalk: crosswalkSchema, classes: z.array(z.strictObject({ code: z.string().regex(/^[0-9]{4}$/), matches: z.array(matchSchema).max(20) })).max(1000) }),
  sha256: digest,
}).refine(value => value.channels.every(row => row.cells.every((cell, index) => cell.buyer_channel === row.buyer_channel && cell.evidence_class === evidenceClasses[index])) && value.evidence_classes.every((item, index) => item.evidence_class === evidenceClasses[index]), "ANSWERABILITY_MATRIX_INCOMPLETE");
export const industryResolutionSchema = z.strictObject({
  crosswalk_version: z.literal("ciiu-rev4ac2022-cpdi/1"), status: z.enum(["unknown", "scheme_not_covered", "version_not_covered", "code_not_in_classification", "resolved"]),
  declared_scheme: z.string().nullable(), declared_version: z.string().nullable(), declared_code: z.string().nullable(),
  path: z.array(nodeSchema).max(4), matches: z.array(matchSchema).max(20), selected_packs: z.array(slug).max(10), reason: text,
});
export const planAnswerabilitySchema = z.strictObject({
  version: z.literal("market-answerability/1"), population: z.enum(populations).nullable(), buyer_channel: buyerChannelSchema.nullable(),
  verdict: z.enum(verdicts).nullable(), summary: z.string().max(1000), cells: z.array(cellSchema).max(7), industry: industryResolutionSchema.nullable(),
});
export type MarketAnswerability = z.infer<typeof catalogSchema>;
export type AnswerabilityCell = z.infer<typeof cellSchema>;
export type IndustryResolution = z.infer<typeof industryResolutionSchema>;
export type IndustryMatch = IndustryResolution["matches"][number];
export type SectorPack = z.infer<typeof packSchema>;
export type Population = typeof populations[number];

export const REVIEWED_CIIU_VERSION = "Rev. 4 A.C. 2022";
export const evidenceClassLabels: Record<typeof evidenceClasses[number], string> = { published_procurement: "Compras públicas publicadas", published_incidence: "Incidencia publicada (DANE)", published_expenditure: "Gasto publicado (ENPH histórica, EGIT)", population_economic_context: "Población, empleo y PIB", sector_activity: "Actividad sectorial observada", customer_measurement: "Datos del cliente o medición licenciada", scenario: "Escenario" };
export const cellStatusLabels: Record<typeof cellStatuses[number], string> = { answerable: "Responde", context_only: "Solo contexto", scenario_only: "Solo escenario", not_connected: "Fuente no conectada", not_applicable: "No aplica a este canal", prohibited: "Rechazado para este canal" };
export const verdictLabels: Record<typeof verdicts[number], string> = { answerable: "Se puede responder con compras públicas registradas", routed_to_published_consumer: "Se responde con estimaciones publicadas de consumo", not_answerable_with_current_sources: "No se puede responder con las fuentes actuales" };
export const populationLabels: Record<Population, string> = { public_entities: "Entidades públicas compradoras", households: "Hogares", persons: "Personas (encuestas por persona)", registered_companies: "Empresas registradas", micro_businesses: "Micronegocios (24 ciudades)", territory: "Territorio (contexto general)" };
export const relationLabels: Record<IndustryMatch["relation"], string> = { exact: "exacta", broader: "más amplia que la clase", narrower: "más específica que la clase", related: "relacionada" };
export const reviewLabels: Record<IndustryMatch["status"], string> = { reviewed: "revisada", pending_review: "pendiente de revisión", rejected: "rechazada" };
export const resolutionLabels: Record<IndustryResolution["status"], string> = { unknown: "Industria desconocida", scheme_not_covered: "Esquema sin correspondencia revisada", version_not_covered: "Versión sin correspondencia revisada", code_not_in_classification: "Código fuera de la clasificación publicada", resolved: "Clase publicada" };
export const cellTone = (status: typeof cellStatuses[number]) => status === "answerable" ? "success" as const : status === "prohibited" ? "danger" as const : status === "not_applicable" || status === "not_connected" ? "neutral" as const : "info" as const;

/** Sealed public metadata; verified like buyer snapshots when WebCrypto is available. */
export async function readMarketAnswerability(signal?: AbortSignal): Promise<MarketAnswerability> {
  const parsed = catalogSchema.safeParse(await publicJsonRead("/v1/market-answerability", {}, signal));
  if (!parsed.success) throw new Error("ANSWERABILITY_RESPONSE_INVALID");
  if (globalThis.crypto?.subtle) {
    const { sha256, ...body } = parsed.data;
    const { sha256: crosswalkSha256, ...crosswalk } = parsed.data.industry.crosswalk;
    if (await canonicalHash(body) !== sha256 || await canonicalHash(crosswalk) !== crosswalkSha256) throw new Error("ANSWERABILITY_INTEGRITY_INVALID");
  }
  return parsed.data;
}

export function channelRow(catalog: MarketAnswerability, channel: z.infer<typeof buyerChannelSchema>) {
  return catalog.channels.find(item => item.buyer_channel === channel)!;
}

/** Exact lookup only: unknown, other schemes, other versions and absent codes select nothing. */
export function resolveDeclaredIndustry(catalog: MarketAnswerability, industry: BuyerCommercialContext["buyer_industry"]): IndustryResolution {
  const crosswalk = catalog.industry.crosswalk;
  const base = { crosswalk_version: crosswalk.crosswalk_version, path: [], matches: [], selected_packs: [] };
  if (industry.status === "unknown") return { ...base, status: "unknown", declared_scheme: null, declared_version: null, declared_code: null, reason: "Industria del comprador desconocida explícitamente; no se selecciona un paquete sectorial." };
  const declared = { declared_scheme: industry.scheme, declared_version: industry.version, declared_code: industry.code };
  if (industry.scheme !== crosswalk.source.scheme) return { ...base, ...declared, status: "scheme_not_covered", reason: "Solo la CIIU Rev. 4 A.C. 2022 tiene correspondencias revisadas; la relación ISIC-CIIU no se infiere." };
  if (industry.version !== crosswalk.source.version) return { ...base, ...declared, status: "version_not_covered", reason: "La versión declarada no es la CIIU Rev. 4 A.C. 2022; las correlativas entre versiones no se aplican aquí." };
  const entry = catalog.industry.classes.find(item => item.code === industry.code);
  const node = (kind: z.infer<typeof level>, value: string | null | undefined) => crosswalk.nodes.find(item => item.level === kind && item.code === value);
  const leaf = node("class", industry.code), group = node("group", industry.code.slice(0, 3)), division = node("division", industry.code.slice(0, 2));
  const section = node("section", division?.parent);
  if (!entry || !leaf || !group || !division || !section) return { ...base, ...declared, status: "code_not_in_classification", reason: "El código no es una clase de la estructura publicada de la CIIU Rev. 4 A.C. 2022." };
  return { ...base, ...declared, status: "resolved", path: [section, division, group, leaf], matches: entry.matches, selected_packs: [...new Set(entry.matches.filter(item => item.selects_pack).map(item => item.target_code))].sort(), reason: "Clase publicada; la declaración del cliente no verifica que el comprador pertenezca a ella." };
}
