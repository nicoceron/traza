import { activity } from "../measurement";
import { Download, ExternalLink, Search } from "lucide-react";
import { downloadBuyerPage } from "../buyer-export";
import { useSubscription } from "../components/Subscription";
import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, publicReadOptions } from "../api";
import type { GeographyUnit, Page } from "../models";
import { buyerScopeSchema, colombianToday, dateLabels, referenceDateLabels, readBuyers, saveOpportunitySchema, ScopeEpoch, stageLabels, type BuyerObservation, type BuyerResult } from "../opportunities";
import { buyerChannelLabels, buyerChannelSchema, buyerCommercialContextSchema, buyerIndustryLabel, type BuyerCommercialContext } from "../buyer-intent";
import { readMarketAnswerability, REVIEWED_CIIU_VERSION, resolveDeclaredIndustry } from "../market-answerability";
import { BuyerInspectionDrawer, BuyerReceipt } from "../components/BuyerEvidence";
import { ChannelAnswerability, IndustryResolutionView } from "../components/MarketAnswerability";
import { OpportunityPrivatePanel } from "../components/OpportunityPrivatePanel";
import { Badge, EmptyState, ErrorState, LoadingState, PageIntro, Panel } from "../components/ui";
import { rateLimitDetail } from "../rate-limit";

function publishedDate(value: string | null) {
  return value?.replace(/^(\d{4})-(\d{2})-(\d{2})T.*$/, "$3/$2/$1") || "Sin fecha";
}

export function BuyerResults({ result, selected, onSelect, onInspect, onPage, busy }: {
  result: BuyerResult; selected: string[]; onSelect: (id: string) => void;
  onInspect: (row: BuyerObservation, trigger: HTMLButtonElement) => void;
  onPage?: (page: number) => void; busy?: boolean;
}) {
  const [exportError, setExportError] = useState(false);
  const snapshot = result.snapshot;
  const { scope, rows } = snapshot;
  const page = scope.page ?? 1;
  const exportRows = async () => {
    setExportError(false);
    try { await downloadBuyerPage(snapshot, selected); activity("buyer_export"); }
    catch { setExportError(true); }
  };
  const navigation = onPage && (snapshot.truncated || page > 1) ? <div className="buyer-paging">
    <button type="button" className="button button-secondary" disabled={busy || page === 1} onClick={() => onPage(page - 1)}>Anterior</button>
    <span>Página {page}</span>
    <button type="button" className="button button-secondary" disabled={busy || !snapshot.truncated || page >= 10} onClick={() => onPage(page + 1)}>Siguiente</button>
  </div> : null;
  const stamp = new Date(snapshot.observed_at).toLocaleString("es-CO", { timeZone: "America/Bogota", dateStyle: "medium", timeStyle: "short" });
  return <Panel className="buyer-results" title={stageLabels[scope.stage]} subtitle={`${dateLabels[snapshot.date_basis]} · ${scope.year} · ${scope.department ? "Departamento " + scope.department : "Nacional"}`}
    action={rows.length ? <button className="button button-secondary" onClick={() => void exportRows()} disabled={busy}><Download size={16} />Descargar CSV · {selected.length ? `selección (${selected.length})` : "esta página"}</button> : null}>
    <div className="buyer-toolbar">
      <Badge tone="info">{rows.length} registros en esta página{snapshot.truncated ? " · hay más" : ""}</Badge>
      {navigation}
    </div>
    <p className="buyer-help">{result.cache_state === "reused" ? "Captura reutilizada" : "Consulta a la fuente"} · {stamp} (Colombia). No es un total nacional. {scope.order === "upcoming" ? `Ventana de 90 días desde ${scope.window_start}. ` : ""}
      {scope.stage === "plans" ? "Un plan expresa una intención de compra." : scope.stage === "contracts" ? "El fin de un contrato no confirma una renovación." : "Verifica el cronograma y las adendas en SECOP antes de participar."}</p>
    {exportError ? <p role="alert">No se pudo verificar el archivo. Usa HTTPS o localhost y vuelve a consultar.</p> : null}
    {page === 10 && snapshot.truncated ? <p role="status">Llegaste a la página 10. Acota la búsqueda para consultar otras coincidencias.</p> : null}
    {rows.length ? <>
      <p className="buyer-help">Selecciona hasta 10 registros de una página para guardar un caso o descargar solo tu selección. El CSV contiene exclusivamente datos públicos.</p>
      <ol className="buyer-list" aria-label="Registros de SECOP II">
        {rows.map(row => {
          const chosen = selected.includes(row.observation_id);
          return <li key={row.observation_id} className={chosen ? "buyer-choice" : ""}>
            <input type="checkbox" aria-label={`Seleccionar ${row.record_id}`} checked={chosen} disabled={busy || (selected.length >= 10 && !chosen)} onChange={() => onSelect(row.observation_id)} />
            <div>
              <h3>{row.buyer_name}</h3>
              <p className="buyer-help">{[row.buyer_city, row.buyer_department, row.record_id, row.classification].filter(Boolean).join(" · ")}</p>
              <p className="buyer-description">{row.description}</p>
              <div className="buyer-row-actions">
                <button type="button" className="button button-secondary" aria-haspopup="dialog" aria-label={`Inspeccionar ${row.record_id}`} onClick={event => onInspect(row, event.currentTarget)}>Inspeccionar</button>
                {row.source_url ? <a href={row.source_url} target="_blank" rel="noreferrer">Registro oficial <ExternalLink size={13} /></a> : <span>Sin enlace oficial</span>}
              </div>
            </div>
            <div className="buyer-dates">
              {row.source_status ? <strong>{row.source_status}</strong> : null}
              <span>{referenceDateLabels[scope.stage]} · {publishedDate(row.reference_date)}</span>
              <span>{scope.stage === "processes" ? "Recepción publicada" : scope.stage === "contracts" ? "Fin publicado" : "Recepción prevista"} · {publishedDate(row.end_date)}</span>
            </div>
          </li>;
        })}
      </ol>
      {navigation}
    </> : <EmptyState title="Sin observaciones para este alcance" detail="Prueba otra frase o cambia el año. Una consulta sin coincidencias no descarta otras compras." />}
    <p className="buyer-help"><a href={snapshot.source_url} target="_blank" rel="noreferrer">SECOP II · Colombia Compra Eficiente</a> · Selección y normalización por Traza · <a href="https://creativecommons.org/licenses/by-sa/4.0/" target="_blank" rel="noreferrer">CC BY-SA 4.0</a></p>
    <BuyerReceipt snapshot={snapshot} />
  </Panel>;
}

function searchError(failure: unknown) {
  const code = failure instanceof Error ? failure.message : "";
  if (code === "BUYER_QUEUE_EXPIRED") return "Tu turno venció. Vuelve a consultar para iniciar una búsqueda nueva.";
  if (code === "BUYER_SOURCE_CHANGED") return "La publicación cambió o la búsqueda venció. Vuelve a consultar desde la primera página.";
  if (code === "BUYER_QUERY_BUDGET") return "Espera un minuto antes de repetir la misma consulta. Puedes buscar otra frase mientras tanto.";
  if (code === "BUYER_EVIDENCE_BUDGET") return "Falta espacio para guardar la evidencia. Contacta a soporte.";
  if (code === "BUYER_LICENSE_CHANGED") return "La licencia de SECOP requiere revisión. La consulta se ha pausado.";
  if (code === "BUYER_SCHEMA_CHANGED") return "Cambió la estructura de SECOP. La consulta se pausó hasta verificar los campos.";
  if (/TIMEOUT|SOURCE_UNAVAILABLE/.test(code)) return "SECOP no respondió a tiempo. Espera un minuto o acota el término y el departamento.";
  return rateLimitDetail(failure) ?? "No pudimos validar la respuesta de SECOP. Intenta de nuevo más tarde. Esto no equivale a cero resultados.";
}

export function CustomersScreen() {
  const [offering, setOffering] = useState("");
  const [channel, setChannel] = useState("");
  const [industryStatus, setIndustryStatus] = useState("");
  const [industryScheme, setIndustryScheme] = useState("");
  const [versionMode, setVersionMode] = useState("");
  const [industryVersion, setIndustryVersion] = useState("");
  const [industryCode, setIndustryCode] = useState("");
  const [submittedContext, setSubmittedContext] = useState<BuyerCommercialContext | null>(null);
  const { session, canEdit } = useSubscription();
  const permissions = session?.principal.permissions ?? [];
  const canSave = canEdit &&
    (permissions.includes("*") || ["case:create", "case:write", "case:read"].every(permission => permissions.includes(permission)));
  const [order, setOrder] = useState("recent");
  const [windowStart, setWindowStart] = useState(colombianToday);
  const currentYear = Number(colombianToday().slice(0, 4));
  const pages = useRef(new Map<number, BuyerResult>());
  const choices = useRef(new Map<number, string[]>());
  const resultsStart = useRef<HTMLDivElement>(null);
  const [stage, setStage] = useState("");
  const [term, setTerm] = useState("");
  const [year, setYear] = useState("");
  const [location, setLocation] = useState("");
  const [department, setDepartment] = useState("");
  const [specification, setSpecification] = useState("");
  const [note, setNote] = useState("");
  const [title, setTitle] = useState("");
  const [result, setResult] = useState<BuyerResult | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [inspected, setInspected] = useState<BuyerObservation | null>(null);
  const inspectionTrigger = useRef<HTMLButtonElement | null>(null);
  const [progress, setProgress] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [invalidated, setInvalidated] = useState(false);
  const epoch = useRef(new ScopeEpoch());
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => { epoch.current.invalidate(); controller.current?.abort(); }, []);
  useEffect(() => {
    setTitle(""); setSpecification(""); setNote("");
  }, [session]);
  const invalidate = () => {
    pages.current.clear(); choices.current.clear();
    epoch.current.invalidate(); controller.current?.abort();
    setSubmittedContext(null);
    setInvalidated(Boolean(result) || busy); setResult(null); setSelected([]); setInspected(null); setError(""); setBusy(false);
  };
  const geographies = useQuery({
    queryKey: ["geographies", "departments"],
    queryFn: () => api.geographyList<Page<GeographyUnit>>({ schemes: ["DIVIPOLA"], levels: ["department"], limit: 100 }, publicReadOptions("public_buyer_geography")),
    enabled: location === "department" && stage !== "plans", retry: false,
  });
  // Reviewed public metadata, read once a channel is chosen; the industry is resolved locally.
  const answerability = useQuery({ queryKey: ["market-answerability"], queryFn: ({ signal }) => readMarketAnswerability(signal), enabled: Boolean(channel), staleTime: Infinity, retry: false });
  const declaredVersion = industryScheme === "CIIU" && versionMode === "reviewed" ? REVIEWED_CIIU_VERSION : industryVersion;
  const context = buyerCommercialContextSchema.safeParse({ schema_version: "buyer-intent/1", buyer_channel: channel, buyer_industry: industryStatus === "unknown" ? { status: "unknown" } : { status: industryStatus, scheme: industryScheme, version: declaredVersion, code: industryCode } });
  const selectedChannel = buyerChannelSchema.safeParse(channel);
  const industry = context.success && answerability.data ? resolveDeclaredIndustry(answerability.data, context.data.buyer_industry) : null;
  const run = async (page = 1, paging = false) => {
    const ticket = epoch.current.invalidate();
    controller.current?.abort();
    setError(""); setInspected(null); setInvalidated(false);
    if (paging && result) {
      choices.current.set(result.snapshot.scope.page ?? 1, selected);
    } else {
      pages.current.clear(); choices.current.clear();
      setResult(null); setSelected([]); setSubmittedContext(null);
    }
    if (channel !== "public_institutions" || !context.success || !offering) {
      setError("Elige tu oferta, el canal público y la industria del comprador. Si no la conoces, selecciona Desconocida."); return;
    }
    if (!stage || !year || !location || (location === "department" && !department)) {
      setError("Completa etapa, año y ubicación del comprador."); return;
    }
    const checked = buyerScopeSchema.safeParse({
      stage, term: term.trim().replace(/\s+/g, " "), year: Number(year),
      department: location === "department" ? department : null, limit: 20,
      ...(stage !== "plans" ? { order } : {}),
      ...(stage !== "plans" && order === "upcoming" ? {window_start: windowStart} : {}),
      ...(page > 1 ? {page, revision: result?.snapshot.source_revision} : {}),
    });
    if (!checked.success) {
      setError(checked.error.issues[0]?.path[0] === "term" ? "Escribe una frase de 3 a 80 caracteres sin enlaces ni comodines." : "Revisa la fecha inicial y los filtros seleccionados."); return;
    }
    if (!paging && page === 1) activity("buyer_submit");
    setProgress("Consultando SECOP…");
    setBusy(true); controller.current = new AbortController();
    try {
      const first = pages.current.get(1);
      if (paging && first && Date.now() - Date.parse(first.snapshot.observed_at) >= 6 * 3_600_000) {
        throw new Error("BUYER_SOURCE_CHANGED");
      }
      const next = pages.current.get(page) ?? await readBuyers(checked.data, AbortSignal.any([controller.current.signal, AbortSignal.timeout(76 * 60_000)]), context.data.buyer_channel, message => {
        if (epoch.current.current(ticket)) setProgress(message);
      });
      if (!epoch.current.current(ticket)) return;
      if (page > 1) {
        const priorIds = new Set([...pages.current.entries()].filter(([index]) => index < page).flatMap(([, entry]) => entry.snapshot.rows.map(row => row.source_row_id)));
        if (next.snapshot.rows.some(row => priorIds.has(row.source_row_id))) throw new Error("BUYER_SOURCE_CHANGED");
      }
      pages.current.set(page, next);
      setSelected(choices.current.get(page) ?? []);
      setResult(next); setSubmittedContext(context.data);
      if (!paging && page === 1) activity(next.snapshot.rows.length ? "buyer_results" : "buyer_empty");
    } catch (failure) {
      if (epoch.current.current(ticket)) {
        setError(searchError(failure));
        if (!paging && page === 1) activity("buyer_error");
      }
    } finally {
      if (epoch.current.current(ticket)) {
        setBusy(false);
        requestAnimationFrame(() => {
          if (epoch.current.current(ticket)) resultsStart.current?.focus();
        });
      }
    }
  };
  const draft = !busy && result && submittedContext ? saveOpportunitySchema.safeParse({ snapshot_id: result.snapshot.snapshot_id, observation_ids: selected, title, offering_kind: offering, commercial_context: submittedContext, specification, note }) : null;
  return <>
    <PageIntro eyebrow="Desarrollo comercial · SECOP II" title="Encontrar clientes" description="Identifica quién compra lo que ofreces. Revisa planes, procesos y contratos publicados por entidades públicas de Colombia." />
    <a href="/consulta.html">Buscar en el índice nacional de SECOP II →</a>
    <Panel title="Definir la consulta" className="buyer-search">
      <form className="case-editor buyer-query" noValidate onSubmit={event => { event.preventDefault(); void run(); }}>
        <label>Frase pública de búsqueda<input placeholder="Ej. computadores, mantenimiento de ascensores" minLength={3} maxLength={80} value={term} onChange={event => { invalidate(); setTerm(event.target.value); }} aria-describedby="public-query-help" autoComplete="off" /></label>
        <p id="public-query-help" className="buyer-help">La frase se envía a Datos Abiertos y se puede reutilizar durante seis horas. Usa texto público, sin datos confidenciales. La coincidencia es literal.</p>
        <div className="buyer-form-grid">
          <label>Tipo de oferta<select value={offering} onChange={event => { invalidate(); setOffering(event.target.value); }}><option value="">Selecciona una opción</option><option value="goods">Bienes</option><option value="service">Servicio</option><option value="mixed">Mixta</option></select></label>
          <label>Canal del comprador<select value={channel} onChange={event => { invalidate(); setChannel(event.target.value); }}><option value="">Selecciona un canal</option>{Object.entries(buyerChannelLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
          <label>Industria del comprador<select value={industryStatus} onChange={event => { invalidate(); setIndustryStatus(event.target.value); }}><option value="">Declara el estado de la industria</option><option value="unknown">Desconocida</option><option value="declared">Tengo una clasificación declarada</option></select></label>
          {industryStatus === "declared" ? <><label>Esquema de industria<select value={industryScheme} onChange={event => { invalidate(); setIndustryScheme(event.target.value); setVersionMode(""); }}><option value="">Selecciona esquema</option><option value="CIIU">CIIU</option><option value="ISIC">ISIC</option></select></label>
            {industryScheme === "CIIU" ? <label>Versión de la CIIU<select value={versionMode} onChange={event => { invalidate(); setVersionMode(event.target.value); }}><option value="">Selecciona versión</option><option value="reviewed">{REVIEWED_CIIU_VERSION} · correspondencia revisada</option><option value="other">Otra versión publicada</option></select></label> : null}
            {industryScheme && (industryScheme !== "CIIU" || versionMode === "other") ? <label>Versión publicada del esquema<input value={industryVersion} maxLength={80} onChange={event => { invalidate(); setIndustryVersion(event.target.value); }} /></label> : null}
            <label>Código de industria declarado<input value={industryCode} inputMode="numeric" maxLength={4} pattern="[0-9]{4}" onChange={event => { invalidate(); setIndustryCode(event.target.value); }} /></label></> : null}
          <label>Etapa de la fuente<select value={stage} onChange={event => { invalidate(); setStage(event.target.value); if (event.target.value === "plans" && location === "department") { setLocation(""); setDepartment(""); } }}><option value="">Selecciona una etapa</option>{Object.entries(stageLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
          <label>Año explícito{stage === "contracts" ? " de firma" : stage === "processes" ? " de publicación" : " del plan"}<select value={year} onChange={event => { invalidate(); setYear(event.target.value); }}><option value="">Selecciona un año</option>{Array.from({ length: currentYear - 2021 }, (_, index) => currentYear - index).map(value => <option key={value} value={value}>{value}</option>)}</select></label>
          <label>Ubicación del comprador<select value={location} onChange={event => { invalidate(); setLocation(event.target.value); setDepartment(""); }}><option value="">Selecciona alcance</option><option value="national">Nacional</option><option value="department" disabled={stage === "plans"}>Departamento del registro del comprador</option></select></label>
          {location === "department" ? <label>Departamento DIVIPOLA<select value={department} disabled={stage === "plans" || !geographies.data} onChange={event => { invalidate(); setDepartment(event.target.value); }}><option value="">Selecciona departamento</option>{geographies.data?.items.filter(item => /^\d{2}$/.test(item.code)).map(item => <option key={item.geography_id} value={item.code}>{item.name} · {item.code}</option>)}</select></label> : null}
          {stage && stage !== "plans" ? <>
            <label>Fechas y orden<select value={order} onChange={event => { invalidate(); setOrder(event.target.value); }}>
              <option value="recent">Más recientes primero</option>
              <option value="upcoming">{stage === "contracts" ? "Fin de contrato en 90 días" : "Recepción en 90 días"}</option>
            </select></label>
            {order === "upcoming" ? <label>Inicio de los 90 días<input type="date" value={windowStart} min={year ? year + "-01-01" : "2022-01-01"} onChange={event => { invalidate(); setWindowStart(event.target.value); }} /></label> : null}
          </> : null}
        </div>
        {stage === "plans" ? <p className="buyer-help">Los planes solo admiten alcance nacional. Las fechas previstas se publican como texto.</p> : null}
        {stage && stage !== "plans" && order === "upcoming" ? <p className="buyer-help">Se mantiene el año de {stage === "contracts" ? "firma" : "primera publicación"}. La ventana incluye la fecha inicial. Comprueba el estado y las modificaciones en SECOP II antes de actuar.</p> : null}
        {geographies.isError && location === "department" ? <ErrorState error={new Error("Referencia departamental no disponible.")} retry={() => void geographies.refetch()} /> : null}
        {selectedChannel.success && channel !== "public_institutions" ? answerability.data ? <ChannelAnswerability catalog={answerability.data} channel={selectedChannel.data} /> : <p role="status">{answerability.isError ? "El resumen por canal no está disponible." : "Verificando cobertura…"}</p> : null}
        {industryStatus === "declared" && industry && selectedChannel.success ? <IndustryResolutionView resolution={industry} packs={answerability.data!.industry.crosswalk.packs} packsApply={selectedChannel.data === "private_businesses"} /> : null}
        <div className="buyer-submit">
          <button className="button button-primary" disabled={busy || channel !== "public_institutions"}><Search size={16} />Consultar fuente pública</button>
          <span className="buyer-help">Solo instituciones públicas · 20 registros por página. La oferta y la industria son contexto privado, no filtros de SECOP.</span>
        </div>
        {channel === "public_institutions" && answerability.data ? <details><summary>¿Qué puedo saber sobre estas compras?</summary><ChannelAnswerability catalog={answerability.data} channel={channel} /></details> : null}
      </form>
    </Panel>
    <div ref={resultsStart} tabIndex={-1} className="buyer-output">
    {invalidated ? <p role="status">El alcance cambió. Los resultados y la selección anteriores ya no están activos; vuelve a consultar.</p> : null}
    {error ? <p className="form-error" role="alert">{error}</p> : null}
    {busy ? <div role="status"><LoadingState label={progress} /><button className="button button-secondary" type="button" onClick={invalidate}>Cancelar búsqueda</button></div> : null}
    {!result && !busy && !error && !invalidated ? <EmptyState title="Define tu primera búsqueda" detail="No se ejecuta una consulta al abrir esta pantalla ni al escribir." /> : null}
    {result && submittedContext ? <p>Canal consultado: {buyerChannelLabels[submittedContext.buyer_channel]}. Industria declarada para la calificación privada: {buyerIndustryLabel(submittedContext.buyer_industry)}.</p> : null}
    {result ? <BuyerResults key={result.snapshot.snapshot_id} result={result} busy={busy} onPage={page => void run(page, true)} selected={selected} onSelect={id => setSelected(current => current.includes(id) ? current.filter(item => item !== id) : current.length < 10 ? [...current, id] : current)} onInspect={(row, trigger) => { inspectionTrigger.current = trigger; setInspected(row); }} /> : null}
    {result ? <BuyerInspectionDrawer snapshot={result.snapshot} row={inspected} onClose={() => setInspected(null)} returnFocus={() => { if (inspectionTrigger.current?.isConnected) inspectionTrigger.current.focus({ preventScroll: true }); }} /> : null}
    </div>
    <Panel title="Calificación privada" subtitle="Esta información no modifica la consulta pública ni acredita encaje del producto.">
      <div className="stack case-editor">
        {!canSave ? <p>{session ? "Tu acceso no permite guardar casos. Puedes descargar los datos públicos." : "Inicia sesión en el espacio privado para escribir y guardar tus notas."}</p> : null}
        <label>Título del caso privado<input disabled={!canSave} value={title} minLength={3} maxLength={300} onChange={event => setTitle(event.target.value)} autoComplete="off" /></label>
        <label>Especificación PRIVADA<textarea disabled={!canSave} rows={4} maxLength={5000} value={specification} onChange={event => setSpecification(event.target.value)} /></label>
        <label>Nota PRIVADA del analista<textarea disabled={!canSave} rows={3} maxLength={5000} value={note} onChange={event => setNote(event.target.value)} /></label>
        <p>{selected.length} de hasta 10 observaciones seleccionadas. Para guardar: oferta, título de 3–300 caracteres y selección explícita. El texto privado se borra al cambiar de sesión o recargar.</p>
      </div>
    </Panel>
    <OpportunityPrivatePanel draft={draft?.success ? draft.data : undefined} />
  </>;
}
