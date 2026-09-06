import { zodResolver } from "@hookform/resolvers/zod";
import { OrganizationWorkbench } from "../components/OrganizationWorkbench";
import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { createColumnHelper, tableFeatures, useTable } from "@tanstack/react-table";
import type { EChartsOption } from "echarts";
import { Download, FileText, Network, Printer, Search, ShieldAlert } from "lucide-react";
import { useMemo, useState, useCallback } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { api, publicReadOptions } from "../api";
import { EChart } from "../components/EChart";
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
  numericChangePercent,
  relationshipSummary,
} from "../ui-model";

const route = getRouteApi("/screening");
const searchSchema = z.object({ q: z.string().trim().min(2, "Escribe al menos dos caracteres.").max(160) });
type SearchValues = z.infer<typeof searchSchema>;
type ScreeningTab = "overview" | "financials" | "procurement" | "network" | "evidence" | "dossier";

const tabItems: Array<{ id: ScreeningTab; label: string }> = [
  { id: "overview", label: "Resumen" },
  { id: "financials", label: "Finanzas" },
  { id: "procurement", label: "Contratación" },
  { id: "network", label: "Relaciones" },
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

function CompanySearch({ entities, pending }: { entities: EntitySummary[]; pending: boolean }) {
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const { register, handleSubmit, formState: { errors } } = useForm<SearchValues>({
    resolver: zodResolver(searchSchema),
    values: { q: search.q },
  });
  const submit = ({ q }: SearchValues) => {
    void navigate({ search: { q, entity: undefined, tab: "overview" } });
  };
  return (
    <Panel title="Buscar organización" subtitle="Usa una razón social o un identificador público. Los identificadores devueltos permanecen enmascarados." className="search-panel">
      <form className="search-form" onSubmit={handleSubmit(submit)}>
        <label>
          <span className="sr-only">Empresa o NIT</span>
          <Search size={18} aria-hidden="true" />
          <input {...register("q")} placeholder="Ej. DISTRACOM o NIT" autoComplete="off" />
        </label>
        <button className="button button-primary" type="submit">Buscar empresa</button>
      </form>
      {errors.q ? <p className="form-error">{errors.q.message}</p> : null}
      {pending ? <div className="inline-loading">Buscando entidades promovidas…</div> : null}
      {entities.length ? (
        <div className="entity-results" aria-label="Resultados de empresa">
          {entities.slice(0, 8).map((entity) => (
            <button
              key={entity.entity_id}
              className={`entity-result ${search.entity === entity.entity_id ? "entity-result-active" : ""}`}
              onClick={() => void navigate({ search: { ...search, entity: entity.entity_id, tab: "overview" } })}
            >
              <span><strong>{entity.preferred_name}</strong><small>{entity.identifiers.map((item) => `${item.scheme} ${item.value_masked}`).join(" · ") || "Sin identificador visible"}</small></span>
              <Badge tone={entity.status === "active" ? "success" : "neutral"}>{humanizeStatus(entity.status)}</Badge>
            </button>
          ))}
        </div>
      ) : null}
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
        <p>{detail.identifiers.map((item) => `${item.scheme} ${item.value_masked}${item.verified ? " · puente verificado" : ""}`).join(" · ") || "Sin identificador público visible"}</p>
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
  const financials = financialYearRows(detail.facts);
  const summary = relationshipSummary(relationships, detail.entity_id);
  const revenueChange = numericChangePercent(financials, "operating_revenue");
  return (
    <div className="stack">
      <CoverageNotice>Este espacio no es un certificado de cumplimiento, una declaración de culpabilidad ni una recomendación crediticia. Las fuentes no conectadas permanecen explícitas.</CoverageNotice>
      <section className="summary-grid">
        <Panel title="Lectura rápida" subtitle="Señales descriptivas calculadas únicamente sobre observaciones promovidas.">
          <div className="stat-grid">
            <Stat label="Ingresos más recientes" value={formatNumber(latestFactValue(detail.facts, "operating_revenue"))} note="Unidad reportada por la fuente" />
            <Stat label="Cambio del periodo" value={revenueChange === null ? "—" : `${revenueChange >= 0 ? "+" : ""}${revenueChange.toFixed(1)}%`} note="Primera vs. última observación" />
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
          <article><span className="finding-index">01</span><div><strong>Identidad promovida</strong><p>{detail.identifiers.some((item) => item.verified) ? "Existe al menos un puente de identificador marcado como verificado por la capa de identidad." : "No se recibió un identificador verificado; no se debe unir por nombre automáticamente."}</p></div></article>
          <article><span className="finding-index">02</span><div><strong>Actividad contractual observada</strong><p>{relationships.length ? `La ventana promovida contiene ${formatNumber(relationships.length)} relaciones con ${formatNumber(summary.uniqueCounterparties)} contrapartes.` : "No se observaron relaciones en la ventana materializada. Esto no prueba ausencia de contratación."}</p></div></article>
          <article><span className="finding-index">03</span><div><strong>Cobertura restrictiva pendiente</strong><p>Listas restrictivas, PEP, procesos judiciales, disciplinarios y fiscales todavía no están conectados en este release.</p></div></article>
        </div>
      </Panel>
    </div>
  );
}

function Financials({ detail }: { detail: EntityDetail }) {
  const inspect = useEvidenceInspector();
  const rows = financialYearRows(detail.facts);
  const option = useMemo<EChartsOption>(() => ({
    backgroundColor: "transparent",
    tooltip: { trigger: "axis", valueFormatter: (value) => formatNumber(value) },
    legend: { textStyle: { color: "#536577" }, top: 0 },
    grid: { left: 24, right: 20, top: 48, bottom: 22, containLabel: true },
    xAxis: { type: "category", data: rows.map((row) => String(row.year)), axisLabel: { color: "#586979" }, axisLine: { lineStyle: { color: "#d5dde5" } } },
    yAxis: { type: "value", axisLabel: { color: "#586979", formatter: (value: number) => new Intl.NumberFormat("es-CO", { notation: "compact" }).format(value) }, splitLine: { lineStyle: { color: "#e5ebf0" } } },
    series: FINANCIAL_METRICS.map((metric, index) => ({
      name: metric.label,
      type: "line",
      smooth: false,
      showSymbol: true,
      symbolSize: 7,
      data: rows.map((row) => row.values[metric.key] ?? null),
      lineStyle: { width: index === 0 ? 3 : 2 },
    })),
  }), [rows]);
  if (!rows.length) return <EmptyState title="Sin historia financiera promovida" detail="No se recibió una revisión financiera respaldada para esta entidad." />;
  return (
    <div className="stack">
      <Panel title="Evolución financiera" subtitle="Valores reportados por la fuente; CPDI no infiere moneda o escala cuando el contrato no la declara.">
        <EChart option={option} label={`Serie financiera de ${detail.preferred_name}`} height={390} />
      </Panel>
      <Panel title="Observaciones por periodo" subtitle="Cada celda conserva su hecho fuente y puede auditarse en la sección Fuentes.">
        <div className="table-scroll">
          <table className="data-table">
            <thead><tr><th>Año</th>{FINANCIAL_METRICS.map((metric) => <th key={metric.key}>{metric.label}</th>)}</tr></thead>
            <tbody>{rows.map((row) => <tr key={row.year}><td><strong>{row.year}</strong></td>{FINANCIAL_METRICS.map((metric) => <td key={metric.key}><button className="table-action" onClick={() => { const facts = detail.facts.filter(fact => fact.fact_type === metric.key && fact.valid_from?.startsWith(String(row.year))); inspect({ title: `${metric.label} · ${row.year}`, evidence: facts.flatMap(fact => fact.evidence), details: [["Valor observado", formatNumber(row.values[metric.key])], ["Unidad", "Reportada por la fuente; no inferida"]] }); }}>{formatNumber(row.values[metric.key])}</button></td>)}</tr>)}</tbody>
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
  const entities = useQuery({
    queryKey: ["entities", search.q],
    queryFn: () => api.entitySearch<Page<EntitySummary>>({ query: search.q, entity_types: ["legal_entity"], limit: 12 }, publicReadOptions("public_company_demo")),
    enabled: search.q.trim().length >= 2,
  });
  const selected = search.entity ? entities.data?.items.find((item) => item.entity_id === search.entity) : entities.data?.items[0];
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
  const ready = detail.data && relationships.data;
  return (
    <>
      <PageIntro eyebrow="Debida diligencia · fuentes públicas" title="Empresa 360" description="Revisa identidad, finanzas, contratación y relaciones. Cada observación conduce a su evidencia; los vacíos no se convierten en un visto bueno." />
      <details className="panel"><summary>Consultar una organización fuera del índice · OFAC · guardar un caso</summary><OrganizationWorkbench /></details>
      <CompanySearch entities={entities.data?.items ?? []} pending={entities.isFetching} />
      {entities.isError ? <ErrorState error={entities.error} retry={() => void entities.refetch()} /> : null}
      {!entities.isLoading && !entities.isError && !selected ? <EmptyState title="Sin organizaciones promovidas" detail="No encontramos una entidad en el índice público acotado. Esto no demuestra que no exista." /> : null}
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
            <TabsContent value="evidence"><SourceCoverage detail={detail.data} relationships={relationships.data.items} /></TabsContent>
            <TabsContent value="dossier"><Dossier detail={detail.data} relationships={relationships.data.items} complete={relationships.data.complete} /></TabsContent>
          </Tabs>
        </div>
      ) : null}
    </>
  );
}
