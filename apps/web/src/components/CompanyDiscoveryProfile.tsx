import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { enrichCompanyCandidate, type CompanyCandidate } from "./CompanyDiscovery";
import { companyCheckDigitLabel } from "./CompanyDiscoveryCoverage";
import { OrganizationWorkbench } from "./OrganizationWorkbench";
import { CompanyOverviewPanel } from "./CompanyOverviewPanel";
import { CompanyProcurementPanel } from "./CompanyProcurementPanel";
import { CompanyReviewPanel, type ReviewTarget } from "./CompanyReviewPanel";
import { usePrivateWorkspace } from "./PrivateWorkspace";
import { Badge, CoverageNotice, EmptyState, ErrorState, LoadingState, Panel } from "./ui";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "./ui/tabs";
import { candidateOverview, readState, reviewState, stateLabels, stateTone, type NextAction } from "../company-overview";
import { readCandidateProcurement } from "../company-procurement";
import { readCandidateReviews } from "../workflows";

type CandidateTab = "overview" | "procurement" | "supersociedades" | "screening" | "review";
const tabItems: Array<{ id: CandidateTab; label: string }> = [
  { id: "overview", label: "Resumen" },
  { id: "procurement", label: "Contratación" },
  { id: "supersociedades", label: "Supersociedades" },
  { id: "screening", label: "Verificar listas" },
  { id: "review", label: "Revisión" },
];

/** A source observation is usable for independent reads without a gold identity. */
export function CompanyDiscoveryProfile({ candidate }: { candidate: CompanyCandidate }) {
  const name = candidate.name;
  const { session } = usePrivateWorkspace();
  const client = useQueryClient();
  const [tab, setTab] = useState<CandidateTab>("overview");
  const [enrich, setEnrich] = useState(false);
  const [year, setYear] = useState(2025);
  const [procurementYear, setProcurementYear] = useState<number | null>(null);
  const [reviewTarget, setReviewTarget] = useState<ReviewTarget>(null);
  const lookup = useQuery({
    queryKey: ["company-discovery-enrichment", candidate.candidate_id],
    queryFn: ({ signal }) => enrichCompanyCandidate(candidate.candidate_id, AbortSignal.any([signal, AbortSignal.timeout(80_000)])),
    enabled: enrich,
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });
  const procurement = useQuery({
    queryKey: ["company-procurement", candidate.candidate_id, procurementYear],
    // The organization BFF allows 50 s and the server deadline is 45 s.
    queryFn: ({ signal }) => readCandidateProcurement(candidate.candidate_id, procurementYear!, AbortSignal.any([signal, AbortSignal.timeout(55_000)])),
    enabled: procurementYear !== null,
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });
  const reviews = useQuery({
    // A review list belongs to one tenant and actor; never reuse it across sessions.
    queryKey: ["company-candidate-reviews", session?.principal.tenant_id, session?.principal.principal_id, candidate.candidate_id],
    queryFn: () => readCandidateReviews(session!.token, candidate.candidate_id),
    enabled: Boolean(session),
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });
  const lookupState = readState(lookup, enrich);
  const procurementState = readState(procurement, procurementYear !== null);
  const reviewsState = reviewState(reviews, Boolean(session));
  const overview = candidateOverview({ candidate, lookup: lookupState, procurement: procurementState, year: procurementYear ?? year, reviews: reviewsState });
  const readProcurement = () => { if (procurementYear === year) void procurement.refetch(); else setProcurementYear(year); };
  const readLookup = () => { if (enrich) void lookup.refetch(); else setEnrich(true); };
  const act = (action: NextAction) => {
    if (action === "consult_procurement" || action === "retry_procurement") { setTab("procurement"); readProcurement(); }
    else if (action === "change_cohort") setTab("procurement");
    else if (action === "consult_supersociedades" || action === "retry_supersociedades") { setTab("supersociedades"); readLookup(); }
    else if (action === "screen_lists") setTab("screening");
    else if (action === "retry_reviews") { setTab("review"); void reviews.refetch(); }
    else if (action === "start_review" || action === "reopen_review" || action === "request_documents") {
      // Reopen and document requests target the latest exact-observation review.
      const latest = reviewsState.status === "ready" ? reviewsState.items[0] : undefined;
      setReviewTarget(!session ? null : action === "start_review" || !latest ? { kind: "new" } : { kind: "case", caseId: latest.case_id, tab: action === "request_documents" ? "requests" : "review" });
      setTab("review");
    }
  };
  return <section className="stack" aria-label="Empresa del directorio aceptado">
    <section className="subject-hero">
      <div>
        <span className="eyebrow">Observación del directorio · no promovida</span>
        <h2>{name}</h2>
        <p>{candidate.identifier_scheme} {candidate.identifier_masked} · {companyCheckDigitLabel(candidate)}</p>
        <div className="tag-row"><Badge tone={stateTone(overview.state)}>{stateLabels[overview.state]}</Badge><Badge tone="warning">Revisión requerida</Badge></div>
      </div>
    </section>
    <CoverageNotice>No es una identidad canónica. El directorio no aporta un dossier financiero ni confirma cumplimiento. Las consultas conservan su evidencia y no promueven ni fusionan la organización.</CoverageNotice>
    <Tabs className="workspace-tabs" value={tab} onValueChange={next => setTab(next as CandidateTab)}>
      <TabsList className="workspace-tablist" aria-label="Secciones de la empresa">{tabItems.map(item => <TabsTrigger key={item.id} value={item.id}>{item.label}</TabsTrigger>)}</TabsList>
      <TabsContent value="overview"><CompanyOverviewPanel overview={overview} onAction={act} /></TabsContent>
      <TabsContent value="procurement"><CompanyProcurementPanel year={year} onYear={value => { setYear(value); setProcurementYear(null); }} state={procurementState} onRead={readProcurement} disabled={procurement.isFetching} /></TabsContent>
      <TabsContent value="supersociedades">
        <Panel title="Observaciones de Supersociedades" subtitle="Consulta por el NIT validado internamente por el servidor. Los nombres fuente se conservan por separado y no se promueve una identidad canónica." action={<button type="button" className="button button-primary" disabled={lookup.isFetching} onClick={readLookup}>Consultar observaciones del candidato</button>}>
          <p>{candidate.observation_count} observaciones del directorio · años fuente: {candidate.source_years.join(", ") || "No declarados"}. {candidate.literal_name_conflict ? "La fuente registra varios nombres para este identificador; requiere revisión." : "No se infieren alias comerciales."}</p>
          {candidate.evidence_truncated ? <p>La lista de recibos de este candidato está acotada; no contiene todas sus observaciones fuente.</p> : null}
          <details><summary>Procedencia del candidato</summary><p>Fuentes: {candidate.source_ids.join(" · ")}</p><p>Identificador de observación: <code>{candidate.candidate_id}</code></p>{candidate.source_revision_ids.map(id => <p key={id}>Revisión: <code>{id}</code></p>)}{candidate.evidence_page_sha256.map(id => <p key={id}>SHA-256 de página fuente: <code>{id}</code></p>)}</details>
          {!enrich ? <EmptyState title="Supersociedades no consultada" detail="Esta consulta es independiente del directorio y de la contratación; no consultarla no equivale a no encontrar registros." /> : null}
          {lookup.isFetching ? <LoadingState label="Consultando publicación de Supersociedades…" /> : null}
          {lookup.isError ? <ErrorState error={new Error("No fue posible validar la lectura de Supersociedades. No equivale a ausencia de registros.")} retry={() => void lookup.refetch()} /> : null}
          {lookup.data && !lookup.isFetching && !lookup.isError ? <>
            <Badge tone={lookup.data.truncated ? "warning" : "info"}>{lookup.data.observations.length} observaciones{lookup.data.truncated ? " · lectura parcial" : ""}</Badge>
            {lookup.data.observations.length ? <div className="table-scroll" role="region" aria-label="Observaciones de Supersociedades" tabIndex={0}><table className="data-table">
              <thead><tr><th scope="col">Nombre publicado</th><th scope="col">Año fuente</th><th scope="col">Departamento / municipio</th><th scope="col">CIIU literal</th></tr></thead>
              <tbody>{lookup.data.observations.map((row, index) => <tr key={index}><td>{row.name}</td><td>{row.source_year ?? "No declarado"}</td><td>{row.department_label ?? "No declarado"} · {row.municipality_label ?? "No declarado"}</td><td>{row.ciiu_literal ?? "No declarado"}</td></tr>)}</tbody>
            </table></div> : <EmptyState title="Sin observaciones en esta consulta" detail="No demuestra inexistencia de la empresa ni ausencia de actividad." />}
            <details><summary>Evidencia de la consulta · {lookup.data.cache_status === "reused" ? "publicación reutilizada" : "publicación consultada"}</summary><p><a href={lookup.data.evidence.source_url} target="_blank" rel="noreferrer">Publicación oficial</a> · recuperada {lookup.data.evidence.retrieved_at}</p><p>SHA-256 fuente: <code>{lookup.data.evidence.source_body_sha256}</code></p><p>Versión: {lookup.data.evidence.normalization_version}</p></details>
          </> : null}
        </Panel>
      </TabsContent>
      <TabsContent value="screening">{tab === "screening" ? <OrganizationWorkbench key={candidate.candidate_id} initialName={name} /> : null}</TabsContent>
      <TabsContent value="review"><CompanyReviewPanel candidate={candidate} reviews={reviewsState} target={reviewTarget} onTarget={setReviewTarget} onRetry={() => void reviews.refetch()} onSaved={() => void client.invalidateQueries({ queryKey: ["company-candidate-reviews"] })} /></TabsContent>
    </Tabs>
  </section>;
}
