import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import type { EChartsOption } from "echarts";
import { Building2, MapPinned, TrendingUp, Users } from "lucide-react";
import { useMemo } from "react";
import { api, publicReadOptions } from "../api";
import { EChart } from "../components/EChart";
import { TerritoryMap } from "../components/TerritoryMap";
import { Badge, CoverageNotice, EmptyState, ErrorState, EvidenceList, LoadingState, PageIntro, Panel, Stat } from "../components/ui";
import type { GeographyProfile, GeographyUnit, MetricResult, Page } from "../models";
import { formatNumber } from "../ui-model";

const route = getRouteApi("/markets");
const metricIds = {
  gdp: "profile-dane-department-gdp-v1",
  population: "profile-dane-department-population-v1",
  cenu: "profile-dane-department-cenu-v1",
  labor: "profile-dane-national-geih-comparator-v1",
  sipsa: "profile-dane-national-sipsa-pulse-v1",
} as const;

const caveatCopy: Record<string, string> = {
  BOUNDARY_UNAVAILABLE_TABLE_FALLBACK_REQUIRED:
    "El perfil tabular se publicó sin geometría embebida; el mapa consulta por separado el límite oficial DANE DIVIPOLA MGN 2025.",
};

function metric(profile: GeographyProfile, id: string): MetricResult | undefined {
  return profile.metrics.find((item) => item.metric_version_id === id);
}

function numeric(value: unknown): number | null {
  const parsed = typeof value === "number" ? value : Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function compact(value: unknown): string {
  const parsed = numeric(value);
  return parsed === null ? "—" : new Intl.NumberFormat("es-CO", { notation: "compact", maximumFractionDigits: 2 }).format(parsed);
}

function percent(value: unknown): string {
  const parsed = numeric(value);
  return parsed === null ? "—" : `${new Intl.NumberFormat("es-CO", { maximumFractionDigits: 2 }).format(parsed)}%`;
}

function lineOption(
  rows: Array<Record<string, unknown>>,
  series: Array<{ key: string; name: string }>,
  axisFormatter: (value: number) => string,
): EChartsOption {
  return {
    backgroundColor: "transparent",
    tooltip: { trigger: "axis" },
    legend: { top: 0, textStyle: { color: "#aebbd0" } },
    grid: { left: 26, right: 18, top: 48, bottom: 26, containLabel: true },
    xAxis: {
      type: "category",
      data: rows.map((row) => String(row.period ?? "")),
      axisLabel: { color: "#8d9bb2", hideOverlap: true },
      axisLine: { lineStyle: { color: "#2d3c56" } },
    },
    yAxis: {
      type: "value",
      axisLabel: { color: "#8d9bb2", formatter: axisFormatter },
      splitLine: { lineStyle: { color: "#1c2a40" } },
    },
    series: series.map((item) => ({
      type: "line",
      name: item.name,
      data: rows.map((row) => numeric(row[item.key])),
      smooth: 0.22,
      showSymbol: false,
      lineStyle: { width: 3 },
      areaStyle: { opacity: series.length === 1 ? 0.08 : 0 },
    })),
    ...(rows.length > 36 ? { dataZoom: [{ type: "inside" as const }, { type: "slider" as const, height: 16, bottom: 0 }] } : {}),
  };
}

function TerritoryProfileView({ profile, onSelectCode }: { profile: GeographyProfile; onSelectCode: (code: string) => void }) {
  const gdp = metric(profile, metricIds.gdp);
  const population = metric(profile, metricIds.population);
  const cenu = metric(profile, metricIds.cenu);
  const labor = metric(profile, metricIds.labor);
  const sipsa = metric(profile, metricIds.sipsa);
  const latestGdp = gdp?.rows.at(-1);
  const population2026 = population?.rows.find((row) => row.period === "2026") ?? population?.rows.at(-1);
  const latestCenu = cenu?.rows.at(-1);
  const latestLabor = labor?.rows.at(-1);
  const evidence = profile.metrics.flatMap((item) => item.evidence);
  const gdpOption = useMemo(() => lineOption(gdp?.rows ?? [], [{ key: "annual_real_growth_percent", name: "Crecimiento real anual" }], (value) => `${value}%`), [gdp]);
  const populationOption = useMemo(() => lineOption(population?.rows ?? [], [
    { key: "total_population", name: "Población total" },
    { key: "urban_population", name: "Urbana" },
    { key: "rural_population", name: "Rural" },
  ], (value) => compact(value)), [population]);
  const laborOption = useMemo(() => lineOption((labor?.rows ?? []).slice(-60), [
    { key: "participation_rate_percent", name: "Participación" },
    { key: "employment_rate_percent", name: "Ocupación" },
    { key: "unemployment_rate_percent", name: "Desempleo" },
  ], (value) => `${value}%`), [labor]);
  return (
    <div className="stack">
      <section className="territory-hero">
        <div>
          <span className="eyebrow">DANE · DIVIPOLA {profile.geography.code}</span>
          <h2>{profile.geography.name}</h2>
          <p>Perfil agregado reutilizable · revisiones oficiales fijadas · sin microdatos personales</p>
          <div className="tag-row"><Badge tone="success">{profile.boundary_version?.status ?? "Referencia promovida"}</Badge><Badge tone="warning">Fuentes con distinto alcance</Badge></div>
        </div>
        <div className="hero-stat-grid">
          <Stat label="Observaciones" value={formatNumber(profile.metrics.reduce((total, item) => total + item.rows.length, 0))} note="En cinco dominios" />
          <Stat label="Revisiones fuente" value={formatNumber(profile.source_revision_ids.length)} note="Identificadores fijados" />
        </div>
      </section>
      <section className="territory-overview-grid">
        <Panel title="Mapa departamental" subtitle="Límite oficial DANE DIVIPOLA MGN 2025; selecciona otro departamento en el mapa.">
          <TerritoryMap selectedCode={profile.geography.code} onSelect={onSelectCode} />
        </Panel>
        <Panel title="Indicadores para contexto" subtitle="Últimas observaciones promovidas del departamento seleccionado.">
          <div className="territory-kpis">
            <article><TrendingUp size={20} /><Stat label="PIB 2025pr" value={latestGdp ? `${formatNumber(latestGdp.current_price_cop_billions)} mil MM COP` : "—"} note={`${percent(latestGdp?.annual_real_growth_percent)} crecimiento real`} /></article>
            <article><Users size={20} /><Stat label="Población 2026" value={compact(population2026?.total_population)} note="Proyección DANE" /></article>
            <article><Building2 size={20} /><Stat label="Unidades económicas" value={compact(latestCenu?.business_unit_count)} note={latestCenu ? `${formatNumber(latestCenu.business_units_per_1000_people)} por 1.000 habitantes` : "CENU 2024"} /></article>
            <article><MapPinned size={20} /><Stat label="Nivel geográfico" value={profile.geography.level} note={`Código ${profile.geography.code}`} /></article>
          </div>
        </Panel>
      </section>
      {gdp?.rows.length ? <Panel title="Actividad económica" subtitle="PIB departamental, variación real anual; los valores 2024 y 2025 conservan su condición provisional/preliminar."><EChart option={gdpOption} label={`Crecimiento real del PIB de ${profile.geography.name}`} height={340} /></Panel> : null}
      {population?.rows.length ? <Panel title="Trayectoria demográfica" subtitle="Proyecciones de población DANE por área, 2018–2050."><EChart option={populationOption} label={`Proyección de población de ${profile.geography.name}`} height={360} /></Panel> : null}
      <Panel title="Contexto nacional de mercado" subtitle="GEIH y el pulso SIPSA se muestran como comparadores nacionales, no como estimaciones del departamento.">
        <CoverageNotice>Alcance protegido: no atribuimos al departamento una tasa GEIH nacional ni convertimos el pulso SIPSA en un índice oficial.</CoverageNotice>
        {latestLabor ? <div className="stat-grid national-kpis"><Stat label="Periodo GEIH" value={String(latestLabor.period ?? "—")} note="Total nacional" /><Stat label="Participación" value={percent(latestLabor.participation_rate_percent)} /><Stat label="Ocupación" value={percent(latestLabor.employment_rate_percent)} /><Stat label="Desempleo" value={percent(latestLabor.unemployment_rate_percent)} /></div> : null}
        {labor?.rows.length ? <EChart option={laborOption} label="Series nacionales GEIH" height={340} /> : null}
        {sipsa?.rows.length ? (
          <div className="sipsa-grid">
            {sipsa.rows.map((row, index) => {
              const change = numeric(row.median_market_change_percent);
              return <article key={`${String(row.product)}-${index}`}><span>{String(row.group ?? "SIPSA")}</span><strong>{String(row.product ?? "Producto")}</strong><Badge tone={change !== null && change >= 0 ? "warning" : "success"}>{change !== null && change >= 0 ? "+" : ""}{percent(change)}</Badge><small>{formatNumber(row.comparable_markets)} mercados comparables · {String(row.previous_period)} → {String(row.latest_period)}</small></article>;
            })}
          </div>
        ) : null}
      </Panel>
      <Panel title="Caveats de interpretación" subtitle="Las limitaciones viajan con los datos y no quedan escondidas en una nota metodológica.">
        <ul className="principle-list">{[...new Set([...profile.caveats, ...profile.metrics.flatMap((item) => item.warnings)])].map((caveat) => <li key={caveat}>{caveatCopy[caveat] ?? caveat}</li>)}</ul>
      </Panel>
      <EvidenceList evidence={evidence} title="Evidencia oficial del perfil" limit={30} />
    </div>
  );
}

export function TerritoryScreen() {
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const geographies = useQuery({
    queryKey: ["geographies", "departments"],
    queryFn: () => api.geographyList<Page<GeographyUnit>>({ schemes: ["DIVIPOLA"], levels: ["department"], limit: 100 }, publicReadOptions("public_territory_pilot")),
  });
  const departments = useMemo(() => [...(geographies.data?.items ?? [])].sort((left, right) => left.name.localeCompare(right.name, "es")), [geographies.data]);
  const selected = departments.find((item) => item.geography_id === search.department) ?? departments[0];
  const profile = useQuery({
    queryKey: ["geography-profile", selected?.geography_id],
    queryFn: () => api.geographyProfile<GeographyProfile>(selected!.geography_id, {}, publicReadOptions("public_territory_pilot")),
    enabled: Boolean(selected),
  });
  const selectCode = (code: string) => {
    const department = departments.find((item) => item.code === code);
    if (department) void navigate({ search: { department: department.geography_id } });
  };
  return (
    <>
      <PageIntro eyebrow="Producto 02 · Territorio y mercado" title="Entiende dónde está cambiando la oportunidad." description="Actividad económica, población, tejido empresarial, empleo y precios en un perfil territorial con alcance y fuentes visibles." />
      <Panel title="Definir territorio" subtitle="Empieza por un departamento. Sectores, productos y municipios se agregarán sobre esta misma columna vertebral.">
        <div className="territory-selector">
          <label><span>Departamento</span><select value={selected?.geography_id ?? ""} disabled={!departments.length} onChange={(event) => void navigate({ search: { department: event.target.value } })}>{departments.map((department) => <option key={department.geography_id} value={department.geography_id}>{department.name} · {department.code}</option>)}</select></label>
          <div><Badge tone="success">33 departamentos promovidos</Badge><Badge tone="warning">Revisión requerida</Badge></div>
        </div>
      </Panel>
      {geographies.isLoading ? <LoadingState label="Cargando referencia DIVIPOLA…" /> : null}
      {geographies.isError ? <ErrorState error={geographies.error} retry={() => void geographies.refetch()} /> : null}
      {!geographies.isLoading && !geographies.isError && !selected ? <EmptyState title="Sin departamentos promovidos" detail="El perfil territorial no está disponible en este release." /> : null}
      {selected && profile.isLoading ? <LoadingState label={`Construyendo perfil de ${selected.name}…`} /> : null}
      {profile.isError ? <ErrorState error={profile.error} retry={() => void profile.refetch()} /> : null}
      {profile.data ? <TerritoryProfileView profile={profile.data} onSelectCode={selectCode} /> : null}
    </>
  );
}
