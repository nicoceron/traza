import { WorkflowWorkspace } from "../components/WorkflowWorkspace";
import { zodResolver } from "@hookform/resolvers/zod";
import { OrganizationWorkbench } from "../components/OrganizationWorkbench";
import { promotedCompanySearchParameters } from "../components/CompanyDiscoverySearch";
import { discoverCompanies, type CompanyCandidate } from "../components/CompanyDiscovery";
import { CompanyDiscoveryProfile } from "../components/CompanyDiscoveryProfile";
import { CompanyDiscoveryCoverage } from "../components/CompanyDiscoveryCoverage";
import { supplierForReview } from "../supplier-handoff";
import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { createColumnHelper, tableFeatures, useTable } from "@tanstack/react-table";
import { Download, FileText, Network, Printer, Search, ShieldAlert } from "lucide-react";
import { useMemo, useState, useCallback, type ReactNode } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { api, publicReadOptions } from "../api";
import { RelationshipGraph } from "../components/RelationshipGraph";
import { useEvidenceInspector } from "../components/EvidenceInspector";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "../components/ui/tabs";
import {
  Badge,
  CoverageNotice,
  EmptyState,
  ErrorState,
  EvidenceList,
  LoadingState,
  PageIntro,
  Panel,
  Stat,
} from "../components/ui";
import type { EntityDetail, EntitySummary, EvidenceRef, Page, Relationship } from "../models";
import { relationshipClusters, type RelationshipCluster } from "../product-model";
import {
  FINANCIAL_METRICS,
  companyCoverageCards,
  financialYearRows,
  formatNumber,
  humanizeStatus,
  latestFactValue,
  relationshipSummary,
} from "../ui-model";

const route = getRouteApi("/screening");
const searchSchema = z.object({ q: z.string().trim().min(3, "Escribe al menos tres caracteres.").max(120, "Usa como máximo 120 caracteres.") });
type SearchValues = z.infer<typeof searchSchema>;
type ScreeningTab = "overview" | "financials" | "procurement" | "network" | "screening" | "evidence" | "dossier";

const tabItems: Array<{ id: ScreeningTab; label: string }> = [
  { id: "overview", label: "Resumen" },
  { id: "financials", label: "Finanzas" },
  { id: "procurement", label: "Contratación" },
  { id: "network", label: "Relaciones" },
  { id: "screening", label: "Verificar listas" },
  { id: "evidence", label: "Fuentes" },
  { id: "dossier", label: "Dossier" },
];

async function loadRelationships(entityId: string): Promise<{ items: Relationship[]; complete: boolean; pages: number }> {
  const items: Relationship[] = [];
  let cursor: string | null = null;
  let pages = 0;
  do {
    const page: Page<Relationship> = await api.entityRelationships<Page<Relationship>>(
      entityId,
      { direction: "both", limit: 100, ...(cursor ? { cursor } : {}) },
      publicReadOptions("public_company_demo"),
    );
    items.push(...page.items);
    cursor = page.next_cursor ?? null;
    pages += 1;
  } while (cursor && pages < 8);
  return { items, complete: cursor === null, pages };
}

function CompanySearch({ entities, pending, onSelectPromoted, children }: { entities: EntitySummary[]; pending: boolean; onSelectPromoted: () => void; children: ReactNode }) {
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const { register, handleSubmit, formState: { errors } } = useForm<SearchValues>({
    resolver: zodResolver(searchSchema),
    values: { q: search.q },
  });
  const submit = ({ q }: SearchValues) => {
    onSelectPromoted();
    void navigate({ search: { q, entity: undefined, tab: "overview" } });
  };
  return (
    <Panel title="Buscar organización" subtitle="Una búsqueda por razón social o NIT consulta entidades promovidas y el directorio fuente. Las dos clases de resultado conservan su identidad y cobertura por separado." className="search-panel">
      <form className="search-form" onSubmit={handleSubmit(submit)}>
        <label>
          <span className="sr-only">Empresa o NIT</span>
          <Search size={18} aria-hidden="true" />
          <input {...register("q")} placeholder="Razón social o NIT" autoComplete="off" />
        </label>
        <button className="button button-primary" type="submit">Buscar empresa</button>
      </form>
      {errors.q ? <p className="form-error">{errors.q.message}</p> : null}
      {pending ? <div className="inline-loading">Buscando entidades promovidas…</div> : null}
      {entities.length ? (
        <div className="entity-results" aria-label="Entidades promovidas">
          <h3>Entidades promovidas</h3>
          {entities.map((entity) => (
            <button
              key={entity.entity_id}
              className={`entity-result ${search.entity === entity.entity_id ? "entity-result-active" : ""}`}
              onClick={() => { onSelectPromoted(); void navigate({ search: { ...search, entity: entity.entity_id, tab: "overview" } }); }}
            >
              <span><strong>{entity.preferred_name}</strong><small>{entity.identifiers.map((item) => `${item.scheme} ${item.value_masked}`).join(" · ") || "Sin identificador visible"}</small></span>
              <Badge tone={entity.status === "active" ? "success" : "neutral"}>{humanizeStatus(entity.status)}</Badge>
            </button>
          ))}
        </div>
      ) : null}
      {children}
    </Panel>
  );
}

function CompanyHeader({ detail, relationships }: { detail: EntityDetail; relationships: Relationship[] }) {
  const years = financialYearRows(detail.facts);
  const summary = relationshipSummary(relationships, detail.entity_id);
  return (
    <section className="subject-hero">
      <div>
        <span className="eyebrow">Organización pública promovida</span>
        <h2>{detail.preferred_name}</h2>
        <p>{detail.identifiers.map((item) => `${item.scheme} ${item.value_masked}${item.verified ? " · identificador verificado en el índice" : ""}`).join(" · ") || "Sin identificador público visible"}</p>
        <div className="tag-row"><Badge tone="success">{humanizeStatus(detail.status)}</Badge><Badge>{humanizeStatus(detail.entity_type)}</Badge><Badge tone="warning">Revisión requerida</Badge></div>
      </div>
      <div className="hero-stat-grid">
        <Stat label="Historia financiera" value={`${years.length} años`} note={years.length ? `${years[0]?.year}–${years.at(-1)?.year}` : "Sin observaciones"} />
        <Stat label="Relaciones SECOP" value={formatNumber(summary.total)} note={`${formatNumber(summary.uniqueCounterparties)} contrapartes`} />
        <Stat label="Domicilio observado" value={String(latestFactValue(detail.facts, "domicile_city") ?? "—")} note={String(latestFactValue(detail.facts, "domicile_department") ?? "Fuente no observada")} />
      </div>
    </section>
  );
}

function Overview({ detail, relationships }: { detail: EntityDetail; relationships: Relationship[] }) {
  const coverage = companyCoverageCards(detail.source_asset_ids, detail.facts, relationships);
  const summary = relationshipSummary(relationships, detail.entity_id);
  return (
    <div className="stack">
      <CoverageNotice>Este espacio no es un certificado de cumplimiento, una declaración de culpabilidad ni una recomendación crediticia. Las fuentes no conectadas permanecen explícitas.</CoverageNotice>
      <section className="summary-grid">
        <Panel title="Lectura rápida" subtitle="Señales descriptivas calculadas únicamente sobre observaciones promovidas.">
          <div className="stat-grid">
            <Stat label="Ingresos · observación numérica" value={String(latestFactValue(detail.facts, "operating_revenue") ?? "—")} note="Moneda y escala sin validar para esta publicación; no es un monto COP." />
            <Stat label="Cambio financiero comparable" value="Pendiente" note="Requiere moneda, escala y continuidad comparables entre periodos." />
            <Stat label="Contrapartes públicas" value={formatNumber(summary.uniqueCounterparties)} note={`${formatNumber(summary.total)} relaciones`} />
            <Stat label="Macrosector" value={String(latestFactValue(detail.facts, "macrosector") ?? "—")} note="Clasificación fuente" />
          </div>
        </Panel>
        <Panel title="Estado de cobertura" subtitle="Presencia de evidencia, no resultado de cumplimiento.">
          <div className="coverage-grid">
            {coverage.map((item) => (
              <article key={item.title}>
                <div><strong>{item.title}</strong><Badge tone={item.tone}>{item.status}</Badge></div>
                <p>{item.description}</p>
              </article>
            ))}
          </div>
        </Panel>
      </section>
      <Panel title="Hallazgos para revisión" subtitle="La plataforma distingue observación, señal e inferencia.">
        <div className="finding-grid">
          <article><span className="finding-index">01</span><div><strong>Identidad promovida</strong><p>{detail.identifiers.some((item) => item.verified) ? "Existe al menos un identificador verificado en el índice; esto no valida automáticamente un enlace entre fuentes." : "No se recibió un identificador verificado; no se debe unir por nombre automáticamente."}</p></div></article>
          <article><span className="finding-index">02</span><div><strong>Actividad contractual observada</strong><p>{relationships.length ? `La ventana promovida contiene ${formatNumber(relationships.length)} relaciones con ${formatNumber(summary.uniqueCounterparties)} contrapartes.` : "No se observaron relaciones en la ventana materializada. Esto no prueba ausencia de contratación."}</p></div></article>
          <article><span className="finding-index">03</span><div><strong>Verificación independiente</strong><p>«Verificar listas» consulta nombres de organizaciones en OFAC y ONU. Este resumen no contiene ese resultado. PEP, procesos judiciales, disciplinarios y fiscales siguen fuera del alcance.</p></div></article>
        </div>
      </Panel>
    </div>
  );
}

function Financials({ detail }: { detail: EntityDetail }) {
  const inspect = useEvidenceInspector();
  const rows = financialYearRows(detail.facts);
  if (!rows.length) return <EmptyState title="Sin historia financiera promovida" detail="No se recibió una revisión financiera respaldada para esta entidad." />;
  return (
    <div className="stack">
      <CoverageNotice>Se conservan las observaciones numéricas y sus recibos. La publicación 6cat-2gcs aún no tiene una moneda y escala verificadas por campo y revisión: no se presentan como pesos, no se agregan y no se calcula crecimiento financiero comparable.</CoverageNotice>
      <Panel title="Observaciones por periodo" subtitle="Cada celda conserva su hecho fuente y puede auditarse en la sección Fuentes.">
        <div className="table-scroll">
          <table className="data-table">
            <thead><tr><th>Año</th>{FINANCIAL_METRICS.map((metric) => <th key={metric.key}>{metric.label}</th>)}</tr></thead>
            <tbody>{rows.map((row) => <tr key={row.year}><td><strong>{row.year}</strong></td>{FINANCIAL_METRICS.map((metric) => <td key={metric.key}><button className="table-action" onClick={() => { const facts = detail.facts.filter(fact => fact.fact_type === metric.key && fact.valid_from?.startsWith(String(row.year))); inspect({ title: `${metric.label} · ${row.year}`, evidence: facts.flatMap(fact => fact.evidence), details: [["Valor numérico retenido", row.values[metric.key] == null ? "Sin observación" : String(row.values[metric.key])], ["Unidad y escala", "No verificadas para esta publicación"]] }); }}>{row.values[metric.key] == null ? "—" : String(row.values[metric.key])}</button></td>)}</tr>)}</tbody>
          </table>
        </div>
      </Panel>
    </div>
  );
}

const procurementFeatures = tableFeatures({});
const procurementHelper = createColumnHelper<typeof procurementFeatures, RelationshipCluster>();
const procurementColumns = procurementHelper.columns([
  procurementHelper.accessor("counterpartyName", { header: "Contraparte", cell: ({ getValue }) => <strong>{getValue()}</strong> }),
  procurementHelper.accessor("relationshipCount", { header: "Relaciones", cell: ({ getValue }) => formatNumber(getValue()) }),
  procurementHelper.accessor("earliestDate", { header: "Desde", cell: ({ getValue }) => getValue()?.slice(0, 10) ?? "—" }),
  procurementHelper.accessor("latestDate", { header: "Hasta", cell: ({ getValue }) => getValue()?.slice(0, 10) ?? "—" }),
  procurementHelper.accessor("evidenceCount", { header: "Recibos", cell: ({ getValue }) => formatNumber(getValue()) }),
  procurementHelper.accessor("reviewStatuses", { header: "Estado", cell: ({ getValue }) => humanizeStatus(getValue().join(", ")) }),
]);

function Procurement({ relationships, subjectId }: { relationships: Relationship[]; subjectId: string }) {
  const [filter, setFilter] = useState("");
  const [page, setPage] = useState(0);
  const [sort, setSort] = useState("count");
  const inspect = useEvidenceInspector();
  const clusters = useMemo(() => relationshipClusters(relationships, subjectId), [relationships, subjectId]);
  const matched = useMemo(() => clusters.filter((item) => item.counterpartyName.toLocaleLowerCase().includes(filter.toLocaleLowerCase())).sort((a, b) => sort === "name" ? a.counterpartyName.localeCompare(b.counterpartyName, "es") : sort === "recent" ? (b.latestDate ?? "").localeCompare(a.latestDate ?? "") : b.relationshipCount - a.relationshipCount), [clusters, filter, sort]);
  const filtered = matched.slice(page * 20, (page + 1) * 20);
  const table = useTable({ features: procurementFeatures, columns: procurementColumns, data: filtered, getRowId: (row) => row.counterpartyId });
  return (
    <div className="stack">
      <Panel title="Actividad de contratación pública" subtitle="Agrupada por contraparte sobre la ventana SECOP promovida; no representa toda la historia contractual.">
        <div className="table-toolbar">
          <label><Search size={16} /><input aria-label="Filtrar contraparte" value={filter} onChange={(event) => { setFilter(event.target.value); setPage(0); }} placeholder="Filtrar contraparte" /></label>
          <select aria-label="Ordenar contrapartes" value={sort} onChange={event => { setSort(event.target.value); setPage(0); }}><option value="count">Más relaciones</option><option value="name">Nombre A–Z</option><option value="recent">Más reciente</option></select>
          <Badge tone="info">{clusters.length} contrapartes · {relationships.length} relaciones</Badge>
        </div>
        {filtered.length ? (
          <div className="table-scroll">
            <table className="data-table">
              <thead>{table.getHeaderGroups().map((group) => <tr key={group.id}>{group.headers.map((header) => <th key={header.id}>{header.isPlaceholder ? null : <table.FlexRender header={header} />}</th>)}<th>Evidencia</th></tr>)}</thead>
              <tbody>{table.getRowModel().rows.map((row) => <tr key={row.id}>{row.getAllCells().map((cell) => <td key={cell.id}><table.FlexRender cell={cell} /></td>)}<td><button className="table-action" onClick={() => inspectCounterparty(row.id, subjectId, relationships, inspect)}>Inspeccionar</button></td></tr>)}</tbody>
            </table>
          </div>
        ) : <EmptyState title="Sin contrapartes coincidentes" detail="Cambia el filtro o revisa la cobertura de la ventana promovida." />}
        <div className="pagination-controls"><span>{matched.length} contrapartes · página {page + 1} de {Math.max(1, Math.ceil(matched.length / 20))}</span><div className="action-row"><button className="button button-secondary" disabled={page === 0} onClick={() => setPage(page - 1)}>Anterior</button><button className="button button-secondary" disabled={(page + 1) * 20 >= matched.length} onClick={() => setPage(page + 1)}>Siguiente</button></div></div>
      </Panel>
    </div>
  );
}

function inspectCounterparty(id: string, subjectId: string, relationships: Relationship[], inspect: ReturnType<typeof useEvidenceInspector>) {
  const rows = relationships.filter(row => row.source_entity_id === id || row.target_entity_id === id);
  const cluster = relationshipClusters(rows, subjectId).find(item => item.counterpartyId === id);
  inspect({ title: cluster?.counterpartyName ?? "Contraparte", evidence: rows.flatMap(row => row.evidence), details: [["Relaciones observadas", String(rows.length)], ["Revisión", cluster?.reviewStatuses.join(", ") ?? "No reportada"], ["Periodo observado", `${cluster?.earliestDate?.slice(0, 10) ?? "—"} → ${cluster?.latestDate?.slice(0, 10) ?? "—"}`], ["Interpretación", "Actividad contractual; no prueba propiedad, control ni una conducta ilícita."]] });
}

function NetworkView({ detail, relationships }: { detail: EntityDetail; relationships: Relationship[] }) {
  const inspect = useEvidenceInspector();
  const select = useCallback((id: string) => inspectCounterparty(id, detail.entity_id, relationships, inspect), [detail.entity_id, relationships, inspect]);
  const clusters = relationshipClusters(relationships, detail.entity_id);
  return (
    <div className="stack">
      <Panel title="Red de relaciones observadas" subtitle="Tamaño de nodo y grosor de arista reflejan frecuencia en la ventana materializada, no control ni propiedad.">
        {relationships.length ? <div className="network-workbench"><RelationshipGraph relationships={relationships} subjectEntityId={detail.entity_id} subjectName={detail.preferred_name} onSelectCounterparty={select} /><div className="network-index" aria-label="Contrapartes de la red">{clusters.slice(0, 80).map(item => <button key={item.counterpartyId} onClick={() => select(item.counterpartyId)}><strong>{item.counterpartyName}</strong><span>{item.relationshipCount} relaciones · inspeccionar</span></button>)}</div></div> : <EmptyState title="Sin relaciones promovidas" detail="No se puede dibujar una red para esta ventana." />}
      </Panel>
      <div className="network-summary">
        <Stat label="Nodos de contraparte" value={formatNumber(clusters.length)} note="Identidades públicas separadas" />
        <Stat label="Aristas fuente" value={formatNumber(relationships.length)} note="Relaciones sin inferir propiedad" />
        <Stat label="Pendientes de revisión" value={formatNumber(clusters.filter((item) => item.reviewStatuses.some((status) => !/approved|source_asserted/i.test(status))).length)} note="La revisión se conserva" />
      </div>
    </div>
  );
}

function SourceCoverage({ detail, relationships }: { detail: EntityDetail; relationships: Relationship[] }) {
  const coverage = companyCoverageCards(detail.source_asset_ids, detail.facts, relationships);
  const evidence = collectEvidence(detail, relationships);
  return (
    <div className="stack">
      <Panel title="Matriz de cobertura" subtitle="“No conectado” y “no observado” son estados distintos; ninguno equivale a un resultado negativo.">
        <div className="coverage-grid coverage-grid-wide">
          {coverage.map((item) => <article key={item.title}><div><strong>{item.title}</strong><Badge tone={item.tone}>{item.status}</Badge></div><p>{item.description}</p></article>)}
          {[
            ["Procesos judiciales", "no conectado"], ["Antecedentes disciplinarios", "no conectado"], ["Responsabilidad fiscal", "no conectado"], ["PEP y beneficiarios finales", "no conectado"], ["Medios adversos", "no conectado"],
          ].map(([title, status]) => <article key={title}><div><strong>{title}</strong><Badge tone="warning">{status}</Badge></div><p>Esta familia todavía no participa en el release y no puede respaldar una conclusión.</p></article>)}
        </div>
      </Panel>
      <EvidenceList evidence={evidence} title="Recibos de la organización" limit={40} />
    </div>
  );
}

function collectEvidence(detail: EntityDetail, relationships: Relationship[]): EvidenceRef[] {
  return [
    ...detail.evidence,
    ...detail.identifiers.flatMap((item) => item.evidence),
    ...detail.facts.flatMap((item) => item.evidence),
    ...relationships.flatMap((item) => item.evidence),
  ];
}

function Dossier({ detail, relationships, complete }: { detail: EntityDetail; relationships: Relationship[]; complete: boolean }) {
  const coverage = companyCoverageCards(detail.source_asset_ids, detail.facts, relationships);
  const summary = relationshipSummary(relationships, detail.entity_id);
  const evidence = collectEvidence(detail, relationships);
  const download = () => {
    const payload = {
      contract: "cpdi-company-dossier-v1",
      generated_at: new Date().toISOString(),
      subject: { entity_id: detail.entity_id, preferred_name: detail.preferred_name, identifiers: detail.identifiers },
      observed: { facts: detail.facts, relationship_summary: summary, relationships_complete: complete },
      coverage,
      evidence,
      conclusion: "review_required",
      warnings: ["No es un certificado de cumplimiento.", "Las familias no conectadas no fueron consultadas."],
    };
    const url = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" }));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `cpdi-${detail.entity_id}-dossier.json`;
    anchor.click();
    URL.revokeObjectURL(url);
  };
  return (
    <div className="stack dossier" id="company-dossier">
      <Panel
        title="Dossier de revisión"
        subtitle="Resumen exportable de hechos observados, cobertura y límites del release."
        action={<div className="action-row"><button className="button button-secondary" onClick={() => window.print()}><Printer size={16} /> Imprimir</button><button className="button button-primary" onClick={download}><Download size={16} /> Evidencia JSON</button></div>}
      >
        <div className="dossier-header"><ShieldAlert size={30} /><div><span className="eyebrow">Conclusión actual</span><strong>Revisión requerida</strong><p>La información conectada permite describir identidad, finanzas y actividad contractual. No permite emitir un clearance de cumplimiento.</p></div></div>
        <div className="stat-grid">
          <Stat label="Sujeto" value={detail.preferred_name} note={detail.identifiers.map((item) => `${item.scheme} ${item.value_masked}`).join(" · ")} />
          <Stat label="Relaciones observadas" value={formatNumber(summary.total)} note={`${formatNumber(summary.uniqueCounterparties)} contrapartes`} />
          <Stat label="Recibos únicos" value={formatNumber(new Set(evidence.map((item) => item.evidence_id)).size)} note="Entidad, hechos y relaciones" />
          <Stat label="Cobertura de relación" value={complete ? "Completa" : "Acotada"} note="Máximo de ocho páginas" />
        </div>
        <div className="dossier-sections">
          <section><h3>Información observada</h3><ul><li>Perfil financiero: {coverage[0]?.status}</li><li>Identidad SECOP: {coverage[1]?.status}</li><li>Contratación SECOP: {coverage[2]?.status}</li></ul></section>
          <section><h3>Información no consultada</h3><ul><li>Listas restrictivas y sanciones</li><li>Procesos judiciales, disciplinarios y fiscales</li><li>PEP, beneficiarios finales y medios adversos</li></ul></section>
          <section><h3>Decisiones prohibidas</h3><ul><li>No declarar inocencia o culpabilidad.</li><li>No fusionar identidades por nombre.</li><li>No usar ausencia de registros como prueba de ausencia.</li></ul></section>
        </div>
      </Panel>
      <EvidenceList evidence={evidence} title="Anexo de evidencia" limit={50} />
    </div>
  );
}

export function ScreeningScreen() {
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const [candidateSelection, setCandidateSelection] = useState<{ query: string; candidate: CompanyCandidate } | null>(null);
  const [manualOpen, setManualOpen] = useState(false);
  const candidate = !search.entity ? (candidateSelection?.query === search.q ? candidateSelection.candidate : supplierForReview(search.candidate, search.q)) : null;
  const entities = useQuery({
    queryKey: ["entities", search.q],
    queryFn: () => api.entitySearch<Page<EntitySummary>>(promotedCompanySearchParameters(search.q), publicReadOptions("public_company_demo")),
    enabled: search.q.trim().length >= 2,
  });
  const directoryQueryValid = search.q.trim().length >= 3 && search.q.trim().length <= 120;
  const directory = useQuery({
    queryKey: ["company-directory", search.q],
    queryFn: ({ signal }) => discoverCompanies(search.q.trim(), AbortSignal.any([signal, AbortSignal.timeout(30_000)])),
    enabled: directoryQueryValid,
    retry: false,
    refetchOnWindowFocus: false,
    staleTime: 60_000,
  });
  const selected = candidate || !search.entity ? undefined : entities.data?.items.find((item) => item.entity_id === search.entity);
  const detail = useQuery({
    queryKey: ["entity", selected?.entity_id],
    queryFn: () => api.entityGet<EntityDetail>(selected!.entity_id, publicReadOptions("public_company_demo")),
    enabled: Boolean(selected),
  });
  const relationships = useQuery({
    queryKey: ["entity", selected?.entity_id, "relationships"],
    queryFn: () => loadRelationships(selected!.entity_id),
    enabled: Boolean(selected),
  });
  const ready = selected && detail.data && relationships.data;
  return (
    <>
      <PageIntro eyebrow="Debida diligencia · fuentes públicas" title="Revisar relación · Empresa 360" description="Elige explícitamente una identidad y revisa sus observaciones. Los vacíos no se convierten en un visto bueno; no se presupone capacidad de suministro." />
      {search.candidate && !candidate ? <CoverageNotice>La selección temporal del proveedor ya no está disponible. Elige de nuevo la observación exacta; no se seleccionará un resultado por nombre automáticamente.</CoverageNotice> : null}
      <CompanySearch entities={entities.isError ? [] : entities.data?.items ?? []} pending={entities.isFetching} onSelectPromoted={() => setCandidateSelection(null)}>
        <h3>Candidatos del directorio fuente</h3>
        {!directoryQueryValid ? <p>El directorio admite entre 3 y 120 caracteres. Ajusta la búsqueda para consultar esta fuente.</p> : null}
        {directory.isFetching ? <LoadingState label="Consultando directorio compartido…" /> : null}
        {directory.isError ? <ErrorState error={new Error("El directorio no devolvió una lectura validada. Las entidades promovidas se consultan por separado.")} retry={() => void directory.refetch()} /> : null}
        {directory.data && !directory.isFetching && !directory.isError ? <>
          <CompanyDiscoveryCoverage result={directory.data} />
          {directory.data.suggestions?.length ? <section aria-label="Sugerencias de escritura"><h4>¿Otra escritura del nombre?</h4><p>Coincidencias aproximadas para revisar, no una identidad confirmada. Seleccionar una sugerencia busca de nuevo su nombre publicado.</p><div className="action-row">{directory.data.suggestions.map(item => <button type="button" className="button button-secondary" key={item.candidate_id} onClick={() => { setCandidateSelection(null); void navigate({ search: { q: item.name, entity: undefined, tab: "overview" } }); }}>{item.name}</button>)}</div></section> : null}
          {directory.data.ambiguous ? <CoverageNotice>Hay varias posibilidades o nombres fuente en conflicto. Selecciona y revisa una observación; no se fusionan por nombre ni identificador.</CoverageNotice> : null}
          {directory.data.candidates.length ? <div className="entity-results" aria-label="Candidatos no canónicos">{directory.data.candidates.map(item => <button type="button" key={item.candidate_id} className={`entity-result ${candidate?.candidate_id === item.candidate_id ? "entity-result-active" : ""}`} aria-pressed={candidate?.candidate_id === item.candidate_id} onClick={() => { setCandidateSelection({ query: search.q, candidate: item }); void navigate({ search: { ...search, entity: undefined, tab: "overview" } }); }}><span><strong>{item.name}</strong><small>{item.identifier_scheme} {item.identifier_masked} · {item.source_years.join(", ") || "Año no declarado"}</small></span><Badge tone="warning">Observación · no promovida</Badge></button>)}</div> : <EmptyState title="Sin candidatos en este directorio" detail="No demuestra inexistencia de la empresa. No incluye todas las sociedades ni alias comerciales inferidos." />}
        </> : null}
      </CompanySearch>
      {!candidate && search.tab !== "screening" ? <details className="panel" onToggle={event => setManualOpen(event.currentTarget.open)}><summary>Consulta manual independiente · OFAC y ONU · guardar un caso</summary>{manualOpen ? <OrganizationWorkbench /> : null}</details> : null}
      {entities.isError ? <ErrorState error={entities.error} retry={() => void entities.refetch()} /> : null}
      {!entities.isLoading && !entities.isError && !entities.data?.items.length ? <EmptyState title="Sin organizaciones promovidas" detail="No encontramos una entidad en el índice público acotado. Revisa también los candidatos del directorio; no necesitan una identidad promovida." /> : null}
      {entities.data?.next_cursor ? <CoverageNotice>La búsqueda promovida muestra una página acotada. Precisa el nombre o NIT para localizar otros resultados.</CoverageNotice> : null}
      {candidate ? <><CompanyDiscoveryProfile key={candidate.candidate_id} candidate={candidate} /><details className="panel"><summary>Guardar revisión y decisión de esta identidad</summary><WorkflowWorkspace draft={{ kind: "relationship", candidateIds: [candidate.candidate_id], title: `Revisión de ${candidate.name}` }} /></details></> : null}
      {selected && (detail.isLoading || relationships.isLoading) ? <LoadingState label="Armando identidad, finanzas, contratación y evidencia…" /> : null}
      {detail.isError ? <ErrorState error={detail.error} retry={() => void detail.refetch()} /> : null}
      {relationships.isError ? <ErrorState error={relationships.error} retry={() => void relationships.refetch()} /> : null}
      {ready ? (
        <div className="company-workspace">
          <CompanyHeader detail={detail.data} relationships={relationships.data.items} />
          {!relationships.data.complete ? <CoverageNotice>La lectura se detuvo en el límite operativo de {relationships.data.pages} páginas. Los conteos de relaciones son mínimos observados.</CoverageNotice> : null}
          <Tabs className="workspace-tabs" value={search.tab} onValueChange={tab => void navigate({ search: { ...search, entity: detail.data.entity_id, tab: tab as ScreeningTab } })}>
            <TabsList className="workspace-tablist" aria-label="Secciones de Empresa 360">{tabItems.map(item => <TabsTrigger key={item.id} value={item.id}>{item.label}</TabsTrigger>)}</TabsList>
            <TabsContent value="overview"><Overview detail={detail.data} relationships={relationships.data.items} /></TabsContent>
            <TabsContent value="financials"><Financials detail={detail.data} /></TabsContent>
            <TabsContent value="procurement"><Procurement key={detail.data.entity_id} relationships={relationships.data.items} subjectId={detail.data.entity_id} /></TabsContent>
            <TabsContent value="network"><NetworkView detail={detail.data} relationships={relationships.data.items} /></TabsContent>
            <TabsContent value="screening"><OrganizationWorkbench key={detail.data.entity_id} initialName={detail.data.preferred_name} /></TabsContent>
            <TabsContent value="evidence"><SourceCoverage detail={detail.data} relationships={relationships.data.items} /></TabsContent>
            <TabsContent value="dossier"><Dossier detail={detail.data} relationships={relationships.data.items} complete={relationships.data.complete} /></TabsContent>
          </Tabs>
        </div>
      ) : null}
    </>
  );
}
