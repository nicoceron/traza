import { zodResolver } from "@hookform/resolvers/zod";
import { OntologyCoverageWorkbench } from "../components/OntologyCoverageWorkbench";
import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { ArrowRight, Database, ExternalLink, Search } from "lucide-react";
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetDescription } from "../components/ui/sheet";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { api, publicReadOptions } from "../api";
import { Badge, CoverageNotice, EmptyState, ErrorState, EvidenceList, LoadingState, PageIntro, Panel, Stat } from "../components/ui";
import type { AssetDetail, CatalogResult, CoverageResult } from "../models";
import { formatNumber, humanizeStatus, shortId } from "../ui-model";

const route = getRouteApi("/sources");
const searchSchema = z.object({ q: z.string().trim().min(2).max(160) });
type SearchValues = z.infer<typeof searchSchema>;
const quickTopics = ["DANE", "SECOP", "SIPSA", "ICDE", "IDEAM", "Banco de la República"];

function AssetDrawer({ assetId, close }: { assetId: string; close: () => void }) {
  const detail = useQuery({
    queryKey: ["catalog-asset", assetId],
    queryFn: () => api.catalogGetAsset<AssetDetail>(assetId, publicReadOptions("public_catalog_pilot")),
  });
  return (
    <Sheet open onOpenChange={open => { if (!open) close(); }}><SheetContent className="source-inspector">
      <SheetHeader><SheetTitle>Detalle del activo</SheetTitle><SheetDescription>Contrato, revisión y evidencia del productor.</SheetDescription></SheetHeader><div className="inspector-body">
      {detail.isLoading ? <LoadingState label="Cargando contrato del activo…" /> : null}
      {detail.isError ? <ErrorState error={detail.error} retry={() => void detail.refetch()} /> : null}
      {detail.data ? (
        <div className="stack">
          <div className="asset-heading">
            <span className="eyebrow">{detail.data.asset.asset_id}</span>
            <h2>{detail.data.asset.title}</h2>
            <p>{detail.data.asset.publisher_name ?? "Publicador no reportado"} · {detail.data.asset.source_system_id}</p>
            <div className="tag-row"><Badge tone={detail.data.current_revision ? "success" : "warning"}>{detail.data.current_revision ? "Revisión fijada" : "Sin revisión"}</Badge><Badge>{humanizeStatus(detail.data.asset.access_class)}</Badge><Badge>{humanizeStatus(detail.data.asset.status)}</Badge></div>
          </div>
          <div className="stat-grid">
            <Stat label="Campos" value={formatNumber(detail.data.schema.length)} />
            <Stat label="Distribuciones" value={formatNumber(detail.data.distributions.length)} />
            <Stat label="Controles de calidad" value={formatNumber(detail.data.quality_results.length)} />
            <Stat label="Filas reportadas" value={formatNumber(detail.data.current_revision?.source_row_count)} note={detail.data.current_revision?.parsed_row_count !== undefined ? `${formatNumber(detail.data.current_revision?.parsed_row_count)} analizadas` : undefined} />
          </div>
          {detail.data.asset.canonical_url?.startsWith("https://") ? <a className="button button-secondary button-fit" href={detail.data.asset.canonical_url} target="_blank" rel="noreferrer">Abrir página del productor <ExternalLink size={15} /></a> : null}
          <Panel title="Contrato de columnas" subtitle="Tipos y clasificación reportados por la capa normalizada; no se usan para unir automáticamente.">
            {detail.data.schema.length ? <div className="table-scroll" role="region" tabIndex={0} aria-label="Contrato de columnas"><table className="data-table"><thead><tr><th>Campo</th><th>Tipo</th><th>Privacidad</th><th>Descripción</th></tr></thead><tbody>{detail.data.schema.slice(0, 80).map((column) => <tr key={column.name}><td><strong>{column.name}</strong></td><td>{column.logical_type}</td><td>{column.privacy_class ?? "—"}</td><td>{column.description || "—"}</td></tr>)}</tbody></table></div> : <EmptyState title="Sin esquema observado" detail="El activo no incluye un contrato de columnas promovido." />}
          </Panel>
          {detail.data.warnings.length ? <Panel title="Advertencias" subtitle="Límites preservados por la revisión del activo."><ul className="principle-list">{detail.data.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul></Panel> : null}
          <EvidenceList evidence={detail.data.evidence} title="Evidencia del activo" limit={20} />
        </div>
      ) : null}
    </div></SheetContent></Sheet>
  );
}

export function SourcesScreen() {
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const { register, handleSubmit, setValue, formState: { errors } } = useForm<SearchValues>({
    resolver: zodResolver(searchSchema),
    values: { q: search.q },
  });
  const coverage = useQuery({
    queryKey: ["catalog-coverage"],
    queryFn: () => api.catalogCoverage<CoverageResult>({}, publicReadOptions("public_catalog_pilot")),
  });
  const results = useQuery({
    queryKey: ["catalog-search", search.q],
    queryFn: () => api.catalogSearch<CatalogResult>({ query: search.q, limit: 24 }, publicReadOptions("public_catalog_pilot")),
    enabled: search.q.trim().length >= 2,
  });
  const submit = ({ q }: SearchValues) => void navigate({ search: { q, asset: undefined } });
  const quickSearch = (q: string) => {
    setValue("q", q);
    void navigate({ search: { q, asset: undefined } });
  };
  return (
    <>
      <PageIntro eyebrow="Infraestructura de evidencia" title="Explora todas las fuentes reconocidas." description="Catálogo, revisiones, esquema, acceso y advertencias. Esta es la biblioteca del producto, no la experiencia principal." />
      <OntologyCoverageWorkbench />
      <Panel title="Buscar en el inventario normalizado" subtitle="La búsqueda consulta metadatos y contratos; no descarga indiscriminadamente las filas fuente." className="catalog-search-panel">
        <form className="search-form" onSubmit={handleSubmit(submit)}><label><Search size={18} /><input {...register("q")} placeholder="DANE, SECOP, SIPSA, energía, comercio…" /></label><button className="button button-primary" type="submit">Buscar fuentes</button></form>
        {errors.q ? <p className="form-error">Escribe al menos dos caracteres.</p> : null}
        <div className="quick-topics">{quickTopics.map((topic) => <button key={topic} onClick={() => quickSearch(topic)}>{topic}</button>)}</div>
      </Panel>
      {coverage.isLoading ? <LoadingState label="Calculando cobertura del catálogo…" /> : null}
      {coverage.isError ? <ErrorState error={coverage.error} retry={() => void coverage.refetch()} /> : null}
      {coverage.data ? (
        <section className="stack">
        <div className="catalog-kpis">
          <Stat label="Observaciones descubiertas" value={coverage.data.totals.dimensions?.finalized_scans === "0" ? "—" : formatNumber(coverage.data.totals.discovered)} note="Último intento por fuente con contadores cerrados; no activos únicos" />
          <Stat label="Clasificadas" value={coverage.data.totals.dimensions?.finalized_scans === "0" ? "—" : formatNumber(coverage.data.totals.classified)} />
          <Stat label="Inaccesibles" value={coverage.data.totals.dimensions?.finalized_scans === "0" ? "—" : formatNumber(coverage.data.totals.inaccessible)} />
          <Stat label="Sin resolver" value={coverage.data.totals.dimensions?.finalized_scans === "0" ? "—" : formatNumber(coverage.data.totals.unresolved)} />
        </div>
        {coverage.data.warnings?.includes("COVERAGE_INCOMPLETE_SCAN") ? <CoverageNotice>Hay exploraciones sin completar. La cobertura no prueba ausencia de recursos.</CoverageNotice> : null}
        {coverage.data.warnings?.includes("COVERAGE_COUNTS_UNFINALIZED") ? <CoverageNotice>Los contadores de exploraciones en curso todavía no están disponibles y se excluyen de estos totales. No se sustituyen por una exploración anterior.</CoverageNotice> : null}
        <Panel title="Alcance de las exploraciones" subtitle="Cada fuente conserva el último intento. Las fuentes pueden compartir recursos; sus observaciones no son un total de conjuntos únicos.">
          <div className="table-scroll" role="region" aria-label="Exploraciones por fuente" tabIndex={0}>
            <table><thead><tr><th>Fuente</th><th>Exploración</th><th>Estado</th><th>Observaciones</th><th>Fecha</th></tr></thead><tbody>
              {coverage.data.buckets.map((bucket) => <tr key={bucket.dimensions.scan_run_id ?? bucket.dimensions.source_system_id}>
                <td>{bucket.dimensions.source_system_id}</td>
                <td>{bucket.dimensions.scan_run_id ?? "Sin identificador"}<br />{bucket.dimensions.scanner_version ?? "Versión no reportada"}</td>
                <td>{humanizeStatus(bucket.dimensions.status ?? "unknown")}</td>
                <td>{bucket.dimensions.counters_finalized === "false" ? "Contadores aún no disponibles" : formatNumber(bucket.discovered)}</td>
                <td>{bucket.dimensions.started_at ? new Date(bucket.dimensions.started_at).toLocaleString("es-CO") : "No reportada"}</td>
              </tr>)}
            </tbody></table>
          </div>
        </Panel>
        </section>
      ) : null}
      {results.isLoading ? <LoadingState label={`Buscando “${search.q}”…`} /> : null}
      {results.isError ? <ErrorState error={results.error} retry={() => void results.refetch()} /> : null}
      {results.data ? (
        <Panel title="Resultados del catálogo" subtitle={`${formatNumber(results.data.total_estimate)} coincidencias estimadas · ${formatNumber(results.data.items.length)} mostradas.`} action={<Badge tone="info">Metadatos, no filas</Badge>}>
          {results.data.items.length ? <div className="catalog-grid">{results.data.items.map((item) => <article key={item.asset_id} className="catalog-card"><div className="catalog-card-icon"><Database size={18} /></div><span className="eyebrow">{shortId(item.asset_id, 7)}</span><h3>{item.title}</h3><p>{item.publisher_name ?? "Publicador no reportado"} · {humanizeStatus(item.resource_kind)}</p><div className="tag-row"><Badge tone={item.current_revision_id ? "success" : "warning"}>{item.current_revision_id ? "Revisión fijada" : "Sin revisión"}</Badge><Badge>{humanizeStatus(item.access_class)}</Badge></div><button onClick={() => void navigate({ search: { ...search, asset: item.asset_id } })}>Inspeccionar contrato <ArrowRight size={14} /></button></article>)}</div> : <EmptyState title="Sin coincidencias" detail="Prueba otro tema o productor. La ausencia del catálogo no prueba que la información no exista." />}
        </Panel>
      ) : null}
      {search.asset ? <AssetDrawer assetId={search.asset} close={() => void navigate({ search: { q: search.q, asset: undefined } })} /> : null}
    </>
  );
}
