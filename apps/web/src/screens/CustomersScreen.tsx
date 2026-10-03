import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, publicReadOptions } from "../api";
import type { GeographyUnit, Page } from "../models";
import { buyerScopeSchema, dateLabels, referenceDateLabels, readBuyers, saveOpportunitySchema, ScopeEpoch, stageLabels, type BuyerObservation, type BuyerResult } from "../opportunities";
import { buyerChannelLabels, buyerChannelSchema, buyerCommercialContextSchema, buyerIndustryLabel, type BuyerCommercialContext } from "../buyer-intent";
import { readMarketAnswerability, REVIEWED_CIIU_VERSION, resolveDeclaredIndustry } from "../market-answerability";
import { BuyerInspectionDrawer, BuyerReceipt } from "../components/BuyerEvidence";
import { ChannelAnswerability, IndustryResolutionView } from "../components/MarketAnswerability";
import { OpportunityPrivatePanel } from "../components/OpportunityPrivatePanel";
import { Badge, CoverageNotice, EmptyState, ErrorState, LoadingState, PageIntro, Panel } from "../components/ui";
import { rateLimitDetail } from "../rate-limit";

export function BuyerResults({ result, selected, onSelect, onInspect }: { result: BuyerResult; selected: string[]; onSelect: (id: string) => void; onInspect: (row: BuyerObservation, trigger: HTMLButtonElement) => void }) {
  const snapshot = result.snapshot;
  return <Panel title={stageLabels[snapshot.scope.stage]} subtitle={`${snapshot.scope.year} · ${dateLabels[snapshot.date_basis]} · ${snapshot.scope.department ? `Departamento ${snapshot.scope.department}` : "Nacional"}`}>
    <Badge tone={snapshot.truncated ? "warning" : "info"}>{snapshot.returned_count} observaciones devueltas{snapshot.truncated ? " · truncado" : ""}</Badge>
    <p>No es un total nacional ni de compradores únicos. {result.cache_state === "reused" ? "Captura pública reutilizada" : "Captura pública recuperada"}: {snapshot.observed_at}. Orden conservado del servicio; no se ordena por importe ni oportunidad.</p>
    <CoverageNotice>Un plan es intención publicada; un proceso no necesariamente está abierto; un contrato no es una nueva licitación. El texto coincidente no acredita encaje con tu especificación.</CoverageNotice>
    {snapshot.truncated ? <p>Se alcanzó el límite. Acota término, año o geografía compatible; no se descargará la fuente completa.</p> : null}
    {snapshot.rows.length ? <div className="table-scroll"><table className="data-table buyer-table"><caption>Observaciones de compradores públicos · selecciona hasta 10 para un caso</caption>
      <thead><tr><th>Seleccionar</th><th>Comprador / ID literal</th><th>Registro y texto publicado</th><th>Clasificación</th><th>Estado fuente</th><th>{referenceDateLabels[snapshot.scope.stage]}</th><th>Evidencia</th></tr></thead>
      <tbody>{snapshot.rows.map(row => <tr key={row.observation_id}>
        <td><input type="checkbox" aria-label={`Seleccionar ${row.record_id}`} checked={selected.includes(row.observation_id)} disabled={selected.length >= 10 && !selected.includes(row.observation_id)} onChange={() => onSelect(row.observation_id)} /></td>
        <td><strong>{row.buyer_name}</strong><p>{row.buyer_identifier ?? "Identificador no publicado"}</p><small>{row.buyer_department ?? "Departamento no publicado"} · {row.buyer_city ?? "Municipio no publicado"}</small></td>
        <td><strong>{row.record_id}</strong><p className="buyer-literal">{row.description}</p></td><td>{row.classification ?? "No publicada"}</td><td>{row.source_status ?? "No publicado"}</td><td>{row.reference_date ?? "No publicada"}</td>
        <td className="buyer-row-actions"><button type="button" className="button button-secondary" aria-haspopup="dialog" aria-label={`Inspeccionar ${row.record_id}`} onClick={event => onInspect(row, event.currentTarget)}>Inspeccionar</button>{row.source_url ? <p><a href={row.source_url} target="_blank" rel="noreferrer">Registro oficial</a></p> : <p>Sin enlace oficial recibido</p>}</td>
      </tr>)}</tbody>
    </table></div> : <EmptyState title="Sin observaciones para este alcance" detail="La consulta terminó sin filas. No demuestra ausencia de demanda, compradores o contratación fuera de esta fuente y filtro." />}
    <BuyerReceipt snapshot={snapshot} />
  </Panel>;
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
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [invalidated, setInvalidated] = useState(false);
  const epoch = useRef(new ScopeEpoch());
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => { epoch.current.invalidate(); controller.current?.abort(); }, []);
  const invalidate = () => {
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
  const run = async () => {
    const ticket = epoch.current.invalidate(); controller.current?.abort();
    setError(""); setResult(null); setSelected([]); setInspected(null); setInvalidated(false);
    if (!channel || channel !== "public_institutions" || !context.success) {
      setBusy(false); setError(!channel ? "Selecciona el canal del comprador." : channel !== "public_institutions" ? "Este canal no tiene consulta SECOP: las compras públicas no son demanda de empresas privadas ni de hogares. Usa el resumen de respuestas para este canal; no se ejecutó una consulta pública." : "Declara la industria con esquema, versión y código de cuatro dígitos, o elige Desconocida explícitamente."); return;
    }
    const checked = buyerScopeSchema.safeParse({ stage, term, year: year ? Number(year) : 0, department: location === "department" ? department : null, limit: 20 });
    if (!offering || !location || !checked.success) {
      setBusy(false); setError(!offering ? "Selecciona bienes, servicio o mixta." : !location ? "Elige alcance nacional o departamento explícitamente." : checked.error?.issues[0]?.message ?? "Revisa etapa, año, término y departamento."); return;
    }
    setBusy(true); controller.current = new AbortController();
    try {
      const next = await readBuyers(checked.data, AbortSignal.any([controller.current.signal, AbortSignal.timeout(60_000)]), context.data.buyer_channel);
      if (epoch.current.current(ticket)) { setResult(next); setSubmittedContext(context.data); }
    } catch (failure) {
      if (epoch.current.current(ticket)) setError(rateLimitDetail(failure) ?? (failure instanceof Error && /^[A-Z][A-Z_0-9]+$/.test(failure.message) ? failure.message : "La fuente no devolvió una lectura validada. No equivale a cero resultados."));
    } finally { if (epoch.current.current(ticket)) setBusy(false); }
  };
  const draft = result && submittedContext ? saveOpportunitySchema.safeParse({ snapshot_id: result.snapshot.snapshot_id, observation_ids: selected, title, offering_kind: offering, commercial_context: submittedContext, specification, note }) : null;
  return <>
    <PageIntro eyebrow="Desarrollo comercial · compradores públicos" title="Encontrar clientes" description="Busca observaciones de compra publicadas. Elige explícitamente oferta, canal, industria del comprador, etapa, año y alcance; inspecciona la evidencia antes de calificar una oportunidad." />
    <Panel title="Definir la consulta" subtitle="Solo se consulta una etapa al enviar. No hay empresa, departamento ni año preseleccionados.">
      <form className="stack case-editor" noValidate onSubmit={event => { event.preventDefault(); void run(); }}>
        <div className="buyer-form-grid">
          <label>Tipo de oferta<select value={offering} onChange={event => { invalidate(); setOffering(event.target.value); }}><option value="">Selecciona una opción</option><option value="goods">Bienes</option><option value="service">Servicio</option><option value="mixed">Mixta</option></select></label>
          <label>Canal del comprador<select value={channel} onChange={event => { invalidate(); setChannel(event.target.value); }}><option value="">Selecciona un canal</option>{Object.entries(buyerChannelLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
          <label>Industria del comprador<select value={industryStatus} onChange={event => { invalidate(); setIndustryStatus(event.target.value); }}><option value="">Declara el estado de la industria</option><option value="unknown">Desconocida explícitamente</option><option value="declared">Tengo una clasificación declarada</option></select></label>
          {industryStatus === "declared" ? <><label>Esquema de industria<select value={industryScheme} onChange={event => { invalidate(); setIndustryScheme(event.target.value); setVersionMode(""); }}><option value="">Selecciona esquema</option><option value="CIIU">CIIU</option><option value="ISIC">ISIC</option></select></label>
            {industryScheme === "CIIU" ? <label>Versión de la CIIU<select value={versionMode} onChange={event => { invalidate(); setVersionMode(event.target.value); }}><option value="">Selecciona versión</option><option value="reviewed">{REVIEWED_CIIU_VERSION} · correspondencia revisada</option><option value="other">Otra versión publicada</option></select></label> : null}
            {industryScheme && (industryScheme !== "CIIU" || versionMode === "other") ? <label>Versión publicada del esquema<input value={industryVersion} maxLength={80} onChange={event => { invalidate(); setIndustryVersion(event.target.value); }} /></label> : null}
            <label>Código de industria declarado<input value={industryCode} inputMode="numeric" maxLength={4} pattern="[0-9]{4}" onChange={event => { invalidate(); setIndustryCode(event.target.value); }} /></label></> : null}
          <label>Etapa de la fuente<select value={stage} onChange={event => { invalidate(); setStage(event.target.value); }}><option value="">Selecciona una etapa</option>{Object.entries(stageLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
          <label>Año explícito<select value={year} onChange={event => { invalidate(); setYear(event.target.value); }}><option value="">Selecciona un año</option>{[2022, 2023, 2024, 2025, 2026].map(value => <option key={value} value={value}>{value}</option>)}</select></label>
          <label>Ubicación del comprador<select value={location} onChange={event => { invalidate(); setLocation(event.target.value); setDepartment(""); }}><option value="">Selecciona alcance</option><option value="national">Nacional</option><option value="department" disabled={stage === "plans"}>Departamento del registro del comprador</option></select></label>
          {location === "department" ? <label>Departamento DIVIPOLA<select value={department} disabled={stage === "plans" || !geographies.data} onChange={event => { invalidate(); setDepartment(event.target.value); }}><option value="">Selecciona departamento</option>{geographies.data?.items.filter(item => /^\d{2}$/.test(item.code)).map(item => <option key={item.geography_id} value={item.code}>{item.name} · {item.code}</option>)}</select></label> : null}
        </div>
        <p>La industria describe al comprador, no el producto ofrecido, y se conserva como contexto privado: se resuelve en este navegador y nunca entra en la consulta pública. SECOP no filtra por industria; la correspondencia revisada solo selecciona contexto sectorial y sugiere segmentos UNSPSC que no se aplican. La declaración no verifica la industria del comprador.</p>
        {selectedChannel.success ? answerability.data ? <ChannelAnswerability catalog={answerability.data} channel={selectedChannel.data} />
          : answerability.isError ? <p role="alert">No fue posible verificar el resumen de respuestas por canal. No se sustituye por otro ni se infiere; {channel === "public_institutions" ? "la consulta pública sigue disponible." : "este canal no ejecuta una consulta pública."}</p>
          : <p role="status">Verificando qué se puede responder para este canal…</p> : null}
        {industry && selectedChannel.success ? <section aria-label="Industria declarada del comprador"><h3>Industria declarada del comprador</h3><IndustryResolutionView resolution={industry} packs={answerability.data!.industry.crosswalk.packs} packsApply={selectedChannel.data === "private_businesses"} /></section> : null}
        <label>Frase pública de búsqueda<input minLength={3} maxLength={80} value={term} onChange={event => { invalidate(); setTerm(event.target.value); }} aria-describedby="public-query-help" autoComplete="off" /></label>
        <p id="public-query-help">PUBLICA: esta frase se envía a la fuente pública y puede reutilizarse en el caché compartido. No introduzcas condiciones confidenciales. Coincidencia literal, no búsqueda semántica de productos.</p>
        {stage === "plans" ? <p role="status">Planes: solo nacional. Si habías elegido departamento, cambia explícitamente el alcance; no se ignorará el filtro.</p> : null}
        {geographies.isError && location === "department" ? <ErrorState error={new Error("Referencia departamental no disponible. No se sustituirá por un departamento predeterminado.")} /> : null}
        <button className="button button-primary button-fit" disabled={busy || channel !== "public_institutions"}>Consultar fuente pública · hasta 20 filas</button>
      </form>
      <p>Consulta SECOP disponible solo para instituciones públicas. Hogares y empresas privadas reciben su resumen de respuestas, nunca registros de compras públicas como su demanda. No se calculan montos ni aperturas de licitación.</p>
    </Panel>
    {invalidated ? <p role="status">El alcance cambió. Los resultados y la selección anteriores ya no están activos; vuelve a consultar.</p> : null}
    {error ? <p className="form-error" role="alert">{error}</p> : null}
    {busy ? <LoadingState label="Consultando la etapa seleccionada · hasta 60 segundos…" /> : null}
    {!result && !busy && !error && !invalidated ? <EmptyState title="Define tu primera búsqueda" detail="No se ejecuta una consulta al abrir esta pantalla ni al escribir." /> : null}
    {result && submittedContext ? <p>Canal consultado: {buyerChannelLabels[submittedContext.buyer_channel]}. Industria declarada para la calificación privada: {buyerIndustryLabel(submittedContext.buyer_industry)}.</p> : null}
    {result ? <BuyerResults result={result} selected={selected} onSelect={id => setSelected(current => current.includes(id) ? current.filter(item => item !== id) : current.length < 10 ? [...current, id] : current)} onInspect={(row, trigger) => { inspectionTrigger.current = trigger; setInspected(row); }} /> : null}
    {result ? <BuyerInspectionDrawer snapshot={result.snapshot} row={inspected} onClose={() => setInspected(null)} returnFocus={() => { if (inspectionTrigger.current?.isConnected) inspectionTrigger.current.focus({ preventScroll: true }); }} /> : null}
    <Panel title="Calificación privada" subtitle="Esta información no modifica la consulta pública ni acredita encaje del producto.">
      <div className="stack case-editor">
        <label>Título del caso privado<input value={title} minLength={3} maxLength={300} onChange={event => setTitle(event.target.value)} autoComplete="off" /></label>
        <label>Especificación PRIVADA<textarea rows={4} maxLength={5000} value={specification} onChange={event => setSpecification(event.target.value)} /></label>
        <label>Nota PRIVADA del analista<textarea rows={3} maxLength={5000} value={note} onChange={event => setNote(event.target.value)} /></label>
        <p>{selected.length} de hasta 10 observaciones seleccionadas. Para guardar: oferta, título de 3–300 caracteres y selección explícita. El texto privado se pierde al recargar; nunca se incorpora al GET público.</p>
      </div>
    </Panel>
    <OpportunityPrivatePanel draft={draft?.success ? draft.data : undefined} />
  </>;
}
