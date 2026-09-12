import { getRouteApi } from "@tanstack/react-router";
import { useState } from "react";
import { WorkflowWorkspace } from "../components/WorkflowWorkspace";
import { SavedCasesWorkbench } from "../components/SavedCasesWorkbench";
import { OpportunityPrivatePanel } from "../components/OpportunityPrivatePanel";
import { PageIntro } from "../components/ui";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "../components/ui/tabs";
const route = getRouteApi("/cases");
export function CasesScreen() {
  const search = route.useSearch();
  const [tab, setTab] = useState("workflows");
  return <><PageIntro eyebrow="Trabajo privado del cliente" title="Casos" description="Abre casos existentes con tu credencial privada. Reconciliar una oportunidad no crea otro caso; una nota del cliente sigue siendo una declaración." /><Tabs value={tab} onValueChange={setTab}><TabsList aria-label="Tipo de caso privado"><TabsTrigger value="workflows">Trabajo y decisiones</TabsTrigger><TabsTrigger value="opportunities">Oportunidades</TabsTrigger><TabsTrigger value="other">Otros casos</TabsTrigger></TabsList><TabsContent value="workflows">{tab === "workflows" ? <WorkflowWorkspace initialCaseId={search.case ?? ""} /> : null}</TabsContent><TabsContent value="opportunities">{tab === "opportunities" ? <OpportunityPrivatePanel initialCaseId={search.case ?? ""} /> : null}</TabsContent><TabsContent value="other">{tab === "other" ? <SavedCasesWorkbench /> : null}</TabsContent></Tabs></>;
}
