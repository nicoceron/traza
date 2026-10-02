import { useLayoutEffect, useRef, useState } from "react";
import { Link, useSearch } from "@tanstack/react-router";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "../components/PrivateWorkspace";
import { ScenarioWorkspace } from "../components/ScenarioWorkspace";
import { RetainedScenarioWorkspace } from "../components/RetainedScenarioWorkspace";
import { scenarioSearch, type ScenarioSelection } from "../scenario-comparison";
import { PageIntro } from "../components/ui";
import { privateCaseRequest } from "../private-cases";
import { initialContent, mutateWork, reconcileWork, workPending } from "../workflows";

export function ScenariosScreen() {
  const { session } = usePrivateWorkspace();
  const selection = scenarioSearch(useSearch({ strict: false }) as Record<string, unknown>);
  return <>
    <PageIntro eyebrow="Supuestos trazables" title="Escenarios de negocio" description="Calcula necesidades de pintura, carga de lavandería o costo entregado. Cada valor conserva su origen y alcance; el resultado depende de los supuestos indicados." />
    <PrivateWorkspaceAccess />
    {selection.invalid ? <p role="alert">La selección de escenario no es válida. Abre una revisión desde el caso.</p> : session ? selection.case_id ? selection.tenant !== session.principal.tenant_id ? <p role="alert">Esta selección pertenece a otro espacio. No se consultaron sus registros.</p> : <RetainedScenarioWorkspace key={JSON.stringify([session, selection])} token={session.token} tenant={session.principal.tenant_id!} actor={session.principal.principal_id} selection={selection as ScenarioSelection} canWrite={session.principal.permissions.includes("*") || session.principal.permissions.includes("case:write")} /> : <ScenarioCaseActions key={JSON.stringify([session.principal.tenant_id, session.principal.principal_id, session.token, session.expiresAt, session.principal.permissions])} token={session.token} tenant={session.principal.tenant_id!} actor={session.principal.principal_id} /> : null}
  </>;
}

function ScenarioCaseActions({ token, tenant, actor }: { token: string; tenant: string; actor: string }) {
  const [savedCase, setSavedCase] = useState("");
  const [error, setError] = useState("");
  const scope = { tenant, actor };
  const epoch = useRef(0);
  useLayoutEffect(() => () => { epoch.current += 1; }, []);
  return <>
      {workPending(scope) ? <button className="button button-secondary" onClick={() => {
        const generation = epoch.current, current = () => generation === epoch.current;
        void reconcileWork(token, scope, current).then(work => { if (current()) setSavedCase(work.case_id); }).catch(() => { if (current()) setError("El guardado todavía no se ha confirmado; conserva la clave pendiente y vuelve a intentar."); });
      }}>Reconciliar guardado pendiente</button> : null}
      <ScenarioWorkspace calculate={(request, signal) => privateCaseRequest(token, "/v1/scenarios/evaluate", request, crypto.randomUUID(), signal)} onSave={async result => {
        const generation = epoch.current, current = () => generation === epoch.current;
        const content = initialContent(actor);
        content.scope = { ...content.scope, question: result.request.scope.question, geography: result.request.scope.geography, as_of: result.request.scope.as_of };
        const work = await mutateWork(token, scope, "create", "/v1/scenarios", {
          kind: "market", title: result.request.title, content, scenario: result.request,
          opportunity_case_id: null, candidate_ids: [], market_query: "", market_family: "",
        }, current);
        if (current()) setSavedCase(work.case_id);
      }} />
      {savedCase ? <p role="status">Escenario guardado y lectura posterior verificada. <Link to="/cases/$caseId" params={{ caseId: savedCase }}>Abrir caso y generar informe</Link></p> : null}
      {error ? <p role="alert">{error}</p> : null}
  </>;
}
