import { useState } from "react";
import { Link } from "@tanstack/react-router";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "../components/PrivateWorkspace";
import { ScenarioWorkspace } from "../components/ScenarioWorkspace";
import { PageIntro } from "../components/ui";
import { privateCaseRequest } from "../private-cases";
import { initialContent, mutateWork, reconcileWork, workPending } from "../workflows";

export function ScenariosScreen() {
  const { session } = usePrivateWorkspace();
  const [savedCase, setSavedCase] = useState("");
  const [error, setError] = useState("");
  return <>
    <PageIntro eyebrow="Supuestos trazables" title="Escenarios de negocio" description="Calcula necesidades de pintura, carga de lavandería o costo entregado. Cada valor conserva su origen y alcance; el resultado depende de los supuestos indicados." />
    <PrivateWorkspaceAccess />
    {session ? <>
      {workPending() ? <button className="button button-secondary" onClick={() => {
        void reconcileWork(session.token, session.principal.tenant_id!).then(work => setSavedCase(work.case_id)).catch(() => setError("El guardado todavía no se ha confirmado; conserva la clave pendiente y vuelve a intentar."));
      }}>Reconciliar guardado pendiente</button> : null}
      <ScenarioWorkspace key={session.principal.principal_id} calculate={request => privateCaseRequest(session.token, "/v1/scenarios/evaluate", request, crypto.randomUUID())} onSave={async result => {
        const content = initialContent(session.principal.principal_id);
        content.scope = { ...content.scope, question: result.request.scope.question, geography: result.request.scope.geography, as_of: result.request.scope.as_of };
        const work = await mutateWork(session.token, session.principal.tenant_id!, "create", "/v1/scenarios", {
          kind: "market", title: result.request.title, content, scenario: result.request,
          opportunity_case_id: null, candidate_ids: [], market_query: "", market_family: "",
        });
        setSavedCase(work.case_id);
      }} />
      {savedCase ? <p role="status">Escenario guardado y lectura posterior verificada. <Link to="/cases/$caseId" params={{ caseId: savedCase }}>Abrir caso y generar informe</Link></p> : null}
      {error ? <p role="alert">{error}</p> : null}
    </> : null}
  </>;
}
