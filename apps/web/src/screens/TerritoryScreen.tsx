import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import type { EChartsOption } from "echarts";
import { Building2, CircleDollarSign, Factory, MapPinned, TrendingUp, Users } from "lucide-react";
import { useMemo, useState } from "react";
import { api, publicReadOptions } from "../api";
import { EChart } from "../components/EChart";
import { TerritoryMap } from "../components/TerritoryMap";
import { TerritoryComparison } from "../components/TerritoryComparison";
import { SurveyExplorer } from "../components/SurveyExplorer";
import { PublishedConsumerPanel } from "../components/PublishedConsumerBrief";
import { finiteObservation } from "../territory-comparison";
import { Badge, CoverageNotice, EmptyState, ErrorState, EvidenceList, LoadingState, PageIntro, Panel, Stat } from "../components/ui";
import type { GeographyProfile, GeographyUnit, MetricResult, Page } from "../models";
import { formatNumber } from "../ui-model";

const route = getRouteApi("/markets");
const metricIds = {
  gdp: "profile-dane-department-gdp-v2",
  activity: "profile-dane-department-gdp-activity-v1",
  population: "profile-dane-department-population-v2",
  cenu: "profile-dane-department-cenu-v2",
  poverty: "profile-dane-department-poverty-v1",
  capitalIpc: "profile-dane-department-capital-ipc-v1",
  municipalValueAdded: "profile-dane-municipality-value-added-v1",
  municipalIpc: "profile-dane-municipality-ipc-v1",
  labor: "profile-dane-national-geih-comparator-v2",
  ipcSeries: "profile-dane-national-ipc-series-v1",
  ipcSnapshot: "profile-dane-national-ipc-snapshot-v1",
  ipcDivisions: "profile-dane-national-ipc-divisions-v1",
  sipsa: "profile-dane-national-sipsa-pulse-v2",
} as const;

const caveatCopy: Record<string, string> = {
  BOUNDARY_UNAVAILABLE_TABLE_FALLBACK_REQUIRED:
    "El perfil tabular se publicó sin geometría embebida; el mapa consulta por separado el límite oficial DANE DIVIPOLA MGN 2025.",
};

function metric(profile: GeographyProfile | undefined, id: string): MetricResult | undefined {
  return profile?.metrics.find((item) => item.metric_version_id === id);
}

function numeric(value: unknown): number | null {
  return finiteObservation(value);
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
    legend: { top: 0, textStyle: { color: "#536577" } },
    grid: { left: 26, right: 18, top: 48, bottom: 26, containLabel: true },
    xAxis: {
      type: "category",
      data: rows.map((row) => String(row.period ?? "")),
      axisLabel: { color: "#586979", hideOverlap: true },
      axisLine: { lineStyle: { color: "#d5dde5" } },
    },
    yAxis: {
      type: "value",
      axisLabel: { color: "#586979", formatter: axisFormatter },
      splitLine: { lineStyle: { color: "#e5ebf0" } },
    },
    series: series.map((item) => ({
      type: "line",
      name: item.name,
      data: rows.map((row) => numeric(row[item.key])),
      smooth: false,
      showSymbol: false,
      lineStyle: { width: 3 },
      areaStyle: { opacity: series.length === 1 ? 0.08 : 0 },
    })),
    ...(rows.length > 36 ? { dataZoom: [{ type: "inside" as const }, { type: "slider" as const, height: 16, bottom: 0 }] } : {}),
  };
}

function horizontalBarOption(
  rows: Array<Record<string, unknown>>,
  labelKey: string,
  valueKey: string,
  formatter: (value: number) => string,
): EChartsOption {
  const ordered = [...rows].sort((left, right) => (numeric(left[valueKey]) ?? 0) - (numeric(right[valueKey]) ?? 0));
  return {
    backgroundColor: "transparent",
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
    grid: { left: 12, right: 40, top: 12, bottom: 20, containLabel: true },
    xAxis: { type: "value", axisLabel: { color: "#586979", formatter }, splitLine: { lineStyle: { color: "#e5ebf0" } } },
    yAxis: {
      type: "category",
      data: ordered.map((row) => String(row[labelKey] ?? "").slice(0, 48)),
      axisLabel: { color: "#536577", width: 210, overflow: "truncate" },
      axisLine: { lineStyle: { color: "#d5dde5" } },
    },
    series: [{ type: "bar", data: ordered.map((row) => numeric(row[valueKey])), barMaxWidth: 22, itemStyle: { color: "#007f73", borderRadius: [0, 3, 3, 0] } }],
  };
}

async function loadMunicipalities(parentGeographyId: string): Promise<Page<GeographyUnit>> {
  const items: GeographyUnit[] = [];
  let cursor: string | null = null;
  let pages = 0;
  do {
    const page: Page<GeographyUnit> = await api.geographyList<Page<GeographyUnit>>(
      {
        schemes: ["DIVIPOLA"],
        levels: ["municipality"],
        parent_geography_id: parentGeographyId,
        limit: 100,
        ...(cursor ? { cursor } : {}),
      },
      publicReadOptions("public_territory_pilot"),
    );
    items.push(...page.items);
    cursor = page.next_cursor ?? null;
    pages += 1;
  } while (cursor && pages < 20);
  return { items, next_cursor: cursor };
}

function MunicipalProfile({ profile }: { profile: GeographyProfile }) {
  const valueAdded = metric(profile, metricIds.municipalValueAdded);
  const cityIpc = metric(profile, metricIds.municipalIpc);
  const latest = valueAdded?.rows.at(-1);
  const latestIpc = cityIpc?.rows.at(-1);
  const evidence = [...(valueAdded?.evidence ?? []), ...(cityIpc?.evidence ?? [])];
  const valueOption = useMemo(
    () => lineOption(valueAdded?.rows ?? [], [{ key: "current_price_cop_billions", name: "Valor agregado" }], compact),
    [valueAdded],
  );
  const ipcOption = useMemo(
    () => lineOption((cityIpc?.rows ?? []).slice(-48), [{ key: "monthly_variation_percent", name: "Variación mensual IPC" }], (value) => `${value}%`),
    [cityIpc],
  );
  return (
    <section className="stack municipality-workspace">
      <section className="territory-hero">
        <div>
          <span className="eyebrow">Municipio · DIVIPOLA {profile.geography.code}</span>
          <h2>{profile.geography.name}</h2>
          <p>Valor agregado municipal enlazado por código; IPC local solo cuando DANE publica esa ciudad.</p>
        </div>
        <div className="hero-stat-grid">
          <Stat label={`Valor agregado${latest ? ` · ${String(latest.period)}` : ""}`} value={latest ? `${formatNumber(latest.current_price_cop_billions)} mil MM COP` : "Sin dato"} note="Precios corrientes" />
          <Stat label="Peso departamental" value={percent(latest?.department_value_added_share_percent)} note={latest ? `Participación · ${String(latest.period)}` : "Sin observación disponible"} />
          <Stat label="IPC ciudad" value={percent(latestIpc?.monthly_variation_percent)} note={latestIpc ? String(latestIpc.period) : "No publicado para esta ciudad"} />
          <Stat label="Revisiones" value={formatNumber(profile.source_revision_ids.length)} note="Evidencia fijada" />
        </div>
      </section>
      {valueAdded?.rows.length ? <Panel title="Economía municipal" subtitle="Valor agregado a precios corrientes, 2011–2024p; no se presenta como PIB departamental."><EChart option={valueOption} label={`Valor agregado municipal de ${profile.geography.name}`} height={330} /></Panel> : null}
      {latest ? <Panel title={`Composición municipal · ${String(latest.period)}`} subtitle="Grandes actividades económicas publicadas por DANE."><div className="stat-grid national-kpis"><Stat label="Primarias" value={`${formatNumber(latest.primary_activity_cop_billions)} mil MM`} /><Stat label="Secundarias" value={`${formatNumber(latest.secondary_activity_cop_billions)} mil MM`} /><Stat label="Terciarias" value={`${formatNumber(latest.tertiary_activity_cop_billions)} mil MM`} /></div></Panel> : null}
      {cityIpc?.rows.length ? <Panel title="Presión de precios en la ciudad" subtitle="Variación mensual del IPC; ventana reciente de 48 meses."><EChart option={ipcOption} label={`IPC mensual de ${profile.geography.name}`} height={300} /></Panel> : <CoverageNotice>DANE no publica una serie IPC para este municipio. La plataforma no inventa ni hereda el dato de otra ciudad.</CoverageNotice>}
      <EvidenceList evidence={evidence} title="Evidencia del municipio" limit={12} />
    </section>
  );
}

function TerritoryProfileView({ profile, onSelectCode }: { profile: GeographyProfile; onSelectCode: (code: string) => void }) {
  const [view, setView] = useState("overview");
  const gdp = metric(profile, metricIds.gdp);
  const activity = metric(profile, metricIds.activity);
  const population = metric(profile, metricIds.population);
  const cenu = metric(profile, metricIds.cenu);
  const poverty = metric(profile, metricIds.poverty);
  const capitalIpc = metric(profile, metricIds.capitalIpc);
  const labor = metric(profile, metricIds.labor);
  const ipcSeries = metric(profile, metricIds.ipcSeries);
  const ipcSnapshot = metric(profile, metricIds.ipcSnapshot);
  const ipcDivisions = metric(profile, metricIds.ipcDivisions);
  const sipsa = metric(profile, metricIds.sipsa);
  const latestGdp = gdp?.rows.at(-1);
  const latestActivityPeriod = String(activity?.rows.at(-1)?.period ?? "");
  const latestActivities = (activity?.rows ?? []).filter((row) => row.period === latestActivityPeriod);
  const population2026 = population?.rows.find((row) => String(row.period) === "2026");
  const latestCenu = cenu?.rows.at(-1);
  const latestPoverty = poverty?.rows.at(-1);
  const latestLabor = labor?.rows.at(-1);
  const latestCapitalIpc = capitalIpc?.rows.at(-1);
  const currentIpc = ipcSnapshot?.rows.at(-1);
  const evidence = profile.metrics.flatMap((item) => item.evidence);
  const gdpOption = useMemo(() => lineOption(gdp?.rows ?? [], [{ key: "annual_real_growth_percent", name: "Crecimiento real anual" }], (value) => `${value}%`), [gdp]);
  const activityOption = useMemo(() => horizontalBarOption(latestActivities, "activity_name", "department_gdp_share_percent", (value) => `${value}%`), [latestActivities]);
  const populationOption = useMemo(() => lineOption(population?.rows ?? [], [
    { key: "total_population", name: "Población total" },
    { key: "urban_population", name: "Urbana" },
    { key: "rural_population", name: "Rural" },
  ], compact), [population]);
  const povertyOption = useMemo(() => lineOption(poverty?.rows ?? [], [
    { key: "monetary_poverty_percent", name: "Pobreza monetaria" },
    { key: "extreme_poverty_percent", name: "Pobreza extrema" },
  ], (value) => `${value}%`), [poverty]);
  const laborOption = useMemo(() => lineOption((labor?.rows ?? []).slice(-60), [
    { key: "participation_rate_percent", name: "Participación" },
    { key: "employment_rate_percent", name: "Ocupación" },
    { key: "unemployment_rate_percent", name: "Desempleo" },
  ], (value) => `${value}%`), [labor]);
  const ipcOption = useMemo(() => lineOption((ipcSeries?.rows ?? []).slice(-60), [{ key: "monthly_variation_percent", name: "IPC nacional mensual" }], (value) => `${value}%`), [ipcSeries]);
  const capitalIpcOption = useMemo(() => lineOption((capitalIpc?.rows ?? []).slice(-48), [{ key: "monthly_variation_percent", name: "IPC ciudad capital" }], (value) => `${value}%`), [capitalIpc]);
  const divisionOption = useMemo(() => horizontalBarOption(ipcDivisions?.rows ?? [], "division", "annual_variation_percent", (value) => `${value}%`), [ipcDivisions]);
  return (
    <div className="stack">
      <section className="territory-hero">
        <div>
          <span className="eyebrow">DANE · DIVIPOLA {profile.geography.code}</span>
          <h2>{profile.geography.name}</h2>
          <p>Economía, población y condiciones del mercado con evidencia oficial.</p>
          <div className="tag-row"><Badge tone="info">DANE</Badge><Badge>Periodos y cobertura por indicador</Badge></div>
        </div>
        <div className="hero-stat-grid">
          <Stat label="Observaciones" value={formatNumber(profile.metrics.reduce((total, item) => total + item.rows.length, 0))} note={`En ${profile.metrics.length} grupos analíticos`} />
          <Stat label="Revisiones fuente" value={formatNumber(profile.source_revision_ids.length)} note="Identificadores fijados" />
        </div>
      </section>
      <nav className="workspace-sections" aria-label="Secciones del perfil territorial">
        {[
          ["overview", "Resumen"], ["economy", "Economía y sectores"],
          ["population", "Población e ingresos"], ["prices", "Precios"],
          ["labor", "Empleo"], ["sources", "Fuentes y metodología"],
        ].map(([value, label]) => <button key={value} type="button" aria-pressed={view === value} onClick={() => setView(value!)}>{label}</button>)}
      </nav>
      {view === "overview" ? <>
      <section className="territory-overview-grid">
        <Panel title="Mapa departamental" subtitle="Límite oficial DANE DIVIPOLA MGN 2025; selecciona otro departamento en el mapa.">
          <TerritoryMap selectedCode={profile.geography.code} onSelect={onSelectCode} />
        </Panel>
        <Panel title="Indicadores para decidir" subtitle="Últimas observaciones válidas; cada tarjeta conserva su alcance.">
          <div className="territory-kpis">
            <article><TrendingUp size={20} /><Stat label={`PIB${latestGdp ? ` · ${String(latestGdp.period)}` : ""}`} value={latestGdp ? `${formatNumber(latestGdp.current_price_cop_billions)} mil MM COP` : "Sin dato"} note={`${percent(latestGdp?.annual_real_growth_percent)} crecimiento real`} /></article>
            <article><Users size={20} /><Stat label="Población 2026" value={compact(population2026?.total_population)} note={population2026 ? "Proyección DANE" : "Sin observación de 2026 disponible"} /></article>
            <article><Building2 size={20} /><Stat label="Unidades económicas" value={compact(latestCenu?.business_unit_count)} note={latestCenu ? `${formatNumber(latestCenu.business_units_per_1000_people)} por 1.000 habitantes` : "CENU 2024"} /></article>
            <article><CircleDollarSign size={20} /><Stat label="Pobreza monetaria" value={percent(latestPoverty?.monetary_poverty_percent)} note={latestPoverty ? `${String(latestPoverty.period)} · Gini ${formatNumber(latestPoverty.gini)}` : "Sin estimación publicada"} /></article>
            <article><Factory size={20} /><Stat label="Sectores medidos" value={formatNumber(latestActivities.length)} note={`CIIU agrupado · ${latestActivityPeriod}`} /></article>
            <article><MapPinned size={20} /><Stat label="IPC ciudad capital" value={percent(latestCapitalIpc?.monthly_variation_percent)} note={latestCapitalIpc ? `${String(latestCapitalIpc.city_name)} · ${String(latestCapitalIpc.period)}` : "Sin ciudad publicada"} /></article>
          </div>
        </Panel>
      </section>
      </> : null}
      {view === "economy" ? <>
      {gdp?.rows.length ? <Panel title="Actividad económica total" subtitle="PIB departamental y variación real anual; 2024 y 2025 conservan su condición provisional/preliminar."><EChart option={gdpOption} label={`Crecimiento real del PIB de ${profile.geography.name}`} height={330} /></Panel> : null}
      {latestActivities.length ? <Panel title={`Qué mueve la economía · ${latestActivityPeriod}`} subtitle="Participación de cada grupo de actividad en el PIB departamental; códigos enlazados a la publicación CIIU Rev. 4 A.C."><EChart option={activityOption} label={`Composición económica de ${profile.geography.name}`} height={460} /></Panel> : null}
      </> : null}
      {view === "population" ? <>
      {population?.rows.length ? <Panel title="Trayectoria demográfica" subtitle="Proyecciones de población DANE por área, 2018–2050."><EChart option={populationOption} label={`Proyección de población de ${profile.geography.name}`} height={350} /></Panel> : null}
      {poverty?.rows.length ? <Panel title="Ingreso, pobreza y desigualdad" subtitle={`Cobertura oficial 2021–2025. Ingreso per cápita más reciente: ${latestPoverty ? `$${formatNumber(latestPoverty.per_capita_income_cop)}` : "—"}.`}><EChart option={povertyOption} label={`Pobreza monetaria de ${profile.geography.name}`} height={300} /></Panel> : <CoverageNotice>DANE no publica una estimación departamental de pobreza para este territorio en el anexo 2025. La ausencia se conserva explícitamente.</CoverageNotice>}
      </> : null}
      {view === "prices" ? <>
      <Panel title="Inflación y presión de costos" subtitle="IPC nacional, divisiones de gasto y—cuando existe—comparador de la ciudad capital.">
        <CoverageNotice>El IPC de una ciudad no se atribuye al departamento completo. SIPSA queda separado como pulso mayorista de productos, no como inflación oficial.</CoverageNotice>
        {currentIpc ? <div className="stat-grid national-kpis"><Stat label="Periodo IPC" value={String(currentIpc.period)} note="Total nacional" /><Stat label="Mensual" value={percent(currentIpc.monthly_variation_percent)} /><Stat label="Año corrido" value={percent(currentIpc.year_to_date_variation_percent)} /><Stat label="Anual" value={percent(currentIpc.annual_variation_percent)} /></div> : null}
        {ipcSeries?.rows.length ? <EChart option={ipcOption} label="Variación mensual del IPC nacional" height={290} /> : null}
        {capitalIpc?.rows.length ? <EChart option={capitalIpcOption} label={`Variación mensual del IPC en ${String(latestCapitalIpc?.city_name ?? "ciudad capital")}`} height={290} /> : null}
        {ipcDivisions?.rows.length ? <EChart option={divisionOption} label="Variación anual del IPC por división" height={430} /> : null}
      </Panel>
      {sipsa?.rows.length ? <Panel title="Pulso mayorista SIPSA" subtitle="Cambios de precios por producto en mercados comparables; alcance nacional."><div className="sipsa-grid compact-sipsa">{sipsa.rows.slice(0, 4).map((row, index) => { const change = numeric(row.median_market_change_percent); return <article key={`${String(row.product)}-${index}`}><span>{String(row.group ?? "SIPSA")}</span><strong>{String(row.product ?? "Producto")}</strong><Badge tone={change !== null && change >= 0 ? "warning" : "success"}>{change !== null && change >= 0 ? "+" : ""}{percent(change)}</Badge><small>{formatNumber(row.comparable_markets)} mercados · {String(row.previous_period)} → {String(row.latest_period)}</small></article>; })}</div></Panel> : null}
      </> : null}
      {view === "labor" ? <>
      <Panel title="Mercado laboral nacional" subtitle="GEIH se mantiene como comparador nacional hasta promover estimaciones territoriales con su dominio correcto.">
        {latestLabor ? <div className="stat-grid national-kpis"><Stat label="Periodo GEIH" value={String(latestLabor.period ?? "—")} note="Total nacional" /><Stat label="Participación" value={percent(latestLabor.participation_rate_percent)} /><Stat label="Ocupación" value={percent(latestLabor.employment_rate_percent)} /><Stat label="Desempleo" value={percent(latestLabor.unemployment_rate_percent)} /></div> : null}
        {labor?.rows.length ? <EChart option={laborOption} label="Series nacionales GEIH" height={330} /> : null}
      </Panel>
      </> : null}
      {view === "sources" ? <>
      <Panel title="Cobertura y metodología" subtitle="Limitaciones de alcance, periodos y comparabilidad de las fuentes consultadas.">
        <ul className="principle-list">{[...new Set([...profile.caveats, ...profile.metrics.flatMap((item) => item.warnings)])].map((caveat) => <li key={caveat}>{caveatCopy[caveat] ?? caveat}</li>)}</ul>
      </Panel>
      <EvidenceList evidence={evidence} title="Evidencia oficial del perfil" limit={36} />
      </> : null}
    </div>
  );
}

export function TerritoryScreen() {
  const [compare, setCompare] = useState(false);
  const [exploreSurveys, setExploreSurveys] = useState(false);
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const geographies = useQuery({
    queryKey: ["geographies", "departments"],
    queryFn: () => api.geographyList<Page<GeographyUnit>>({ schemes: ["DIVIPOLA"], levels: ["department"], limit: 100 }, publicReadOptions("public_territory_pilot")),
  });
  const departments = useMemo(() => [...(geographies.data?.items ?? [])].sort((left, right) => left.name.localeCompare(right.name, "es")), [geographies.data]);
  const selected = departments.find((item) => item.geography_id === search.department);
  const municipalities = useQuery({
    queryKey: ["geographies", "municipalities", selected?.geography_id],
    queryFn: () => loadMunicipalities(selected!.geography_id),
    enabled: Boolean(selected),
  });
  const municipalityItems = useMemo(() => [...(municipalities.data?.items ?? [])].sort((left, right) => left.name.localeCompare(right.name, "es")), [municipalities.data]);
  const selectedMunicipality = municipalityItems.find((item) => item.geography_id === search.municipality);
  const profile = useQuery({
    queryKey: ["geography-profile", selected?.geography_id],
    queryFn: () => api.geographyProfile<GeographyProfile>(selected!.geography_id, {}, publicReadOptions("public_territory_pilot")),
    enabled: Boolean(selected),
  });
  const municipalProfile = useQuery({
    queryKey: ["geography-profile", selectedMunicipality?.geography_id],
    queryFn: () => api.geographyProfile<GeographyProfile>(selectedMunicipality!.geography_id, {}, publicReadOptions("public_territory_pilot")),
    enabled: Boolean(selectedMunicipality),
  });
  const selectCode = (code: string) => {
    const department = departments.find((item) => item.code === code);
    if (department) void navigate({ search: { department: department.geography_id, municipality: undefined } });
  };
  return (
    <>
      <PageIntro eyebrow="Inteligencia territorial" title="Territorio y mercado" description="Evalúa actividad económica, población y condiciones del mercado con los indicadores oficiales de DANE." actions={<button className="button button-secondary" aria-pressed={compare} onClick={() => setCompare(!compare)}>{compare ? "Cerrar comparación" : "Comparar departamentos"}</button>} />
      <div id="consumo-publicado"><PublishedConsumerPanel {...(search.consumer_family ? { initialFamily: search.consumer_family } : {})} /></div>
      <Panel title="Encuestas, consumo y condiciones de vida" subtitle="Explora estudios y variables; consulta estimaciones solo cuando estén publicadas y verificadas." action={<button type="button" className="button button-secondary" aria-expanded={exploreSurveys} onClick={() => setExploreSurveys(!exploreSurveys)}>{exploreSurveys ? "Cerrar encuestas" : "Explorar encuestas"}</button>}>
        {exploreSurveys ? <SurveyExplorer /> : <p>Consulta el registro por familia, estudio o variable, con límites de cobertura explícitos.</p>}
      </Panel>
      <Panel className="territory-filters">
        <div className="territory-selector territory-selector-grid">
          <label><span>Departamento</span><select value={selected?.geography_id ?? ""} disabled={!departments.length} onChange={(event) => void navigate({ search: { department: event.target.value, municipality: undefined } })}><option value="">Selecciona un departamento</option>{departments.map((department) => <option key={department.geography_id} value={department.geography_id}>{department.name} · {department.code}</option>)}</select></label>
          <label><span>Municipio opcional</span><select value={selectedMunicipality?.geography_id ?? ""} disabled={!municipalityItems.length} onChange={(event) => void navigate({ search: { department: selected?.geography_id, municipality: event.target.value || undefined } })}><option value="">Todos / solo departamento</option>{municipalityItems.map((municipality) => <option key={municipality.geography_id} value={municipality.geography_id}>{municipality.name} · {municipality.code}</option>)}</select></label>
          <div><Badge tone={geographies.isError ? "warning" : "info"}>{geographies.isError ? "Referencia departamental no disponible" : !geographies.data ? "Consultando departamentos" : `${departments.length} departamentos recibidos${geographies.data.next_cursor ? " · página parcial" : ""}`}</Badge><Badge tone={municipalities.isError ? "warning" : "info"}>{municipalities.isError ? "Referencia municipal no disponible" : !municipalities.data ? "Sin lectura municipal disponible" : `${municipalityItems.length} municipios recibidos de ${selected?.name ?? "este departamento"}${municipalities.data.next_cursor ? " · lectura parcial" : ""}`}</Badge><Badge tone="warning">Revisión y alcance visibles</Badge></div>
        </div>
      </Panel>
      {geographies.isLoading ? <LoadingState label="Cargando referencia DIVIPOLA…" /> : null}
      {geographies.isError ? <ErrorState error={geographies.error} retry={() => void geographies.refetch()} /> : null}
      {municipalities.isError ? <ErrorState error={municipalities.error} retry={() => void municipalities.refetch()} /> : null}
      {!geographies.isLoading && !geographies.isError && !selected ? <EmptyState title={departments.length ? "Selecciona el territorio de tu análisis" : "Sin departamentos promovidos"} detail="No se elige automáticamente un departamento. El perfil se consulta solo después de tu selección." /> : null}
      {selected && profile.isLoading ? <LoadingState label={`Construyendo perfil de ${selected.name}…`} /> : null}
      {profile.isError ? <ErrorState error={profile.error} retry={() => void profile.refetch()} /> : null}
      {profile.data && compare ? <div className="territory-filters"><TerritoryComparison key={profile.data.geography.geography_id} profile={profile.data} departments={departments} /></div> : null}
      {profile.data ? <TerritoryProfileView profile={profile.data} onSelectCode={selectCode} /> : null}
      {selectedMunicipality && municipalProfile.isLoading ? <LoadingState label={`Cargando municipio ${selectedMunicipality.name}…`} /> : null}
      {municipalProfile.isError ? <ErrorState error={municipalProfile.error} retry={() => void municipalProfile.refetch()} /> : null}
      {municipalProfile.data ? <MunicipalProfile profile={municipalProfile.data} /> : null}
    </>
  );
}
