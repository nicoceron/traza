import { scenarioSearch } from "./scenario-comparison";
import { workSearch, reportSearch } from "./unfinished-work";
import { changeRoutePath } from "./change-links";
import { findingRoutePath, findingSearch } from "./finding-links";
import { createRootRoute, createRoute, createRouter, lazyRouteComponent } from "@tanstack/react-router";
import { casesSearch, legacyCaseRedirect } from "./case-links";
import { AppShell } from "./AppShell";
import { HomeScreen } from "./screens/HomeScreen";

const screeningTabs = ["overview", "financials", "procurement", "network", "screening", "evidence", "dossier"] as const;
const investigationTabs = ["investigation", "brief", "organization", "cases", "guided", "analysis", "discovery"] as const;

const rootRoute = createRootRoute({ component: AppShell });
const geoRoute = createRoute({
  getParentRoute: () => rootRoute, path: "/geo",
  validateSearch: (search: Record<string, unknown>) => ({
    tab: search.tab === "review" ? "review" as const : "map" as const,
    ...(typeof search.city === "string" && /^[a-z][a-z0-9-]{1,31}$/.test(search.city) ? { city: search.city } : {}),
    ...(typeof search.layer === "string" && /^[a-z][a-z0-9-]{2,63}$/.test(search.layer) ? { layer: search.layer } : {}),
  }),
  component: lazyRouteComponent(() => import("./screens/GeoScreen"), "GeoScreen"),
});
const searchRoute = createRoute({ getParentRoute: () => rootRoute, path: "/search", component: lazyRouteComponent(() => import("./screens/SearchScreen"), "SearchScreen") });
const homeRoute = createRoute({ getParentRoute: () => rootRoute, path: "/", component: HomeScreen });
const screeningRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/screening",
  validateSearch: (search: Record<string, unknown>) => ({
    q: typeof search.q === "string" ? search.q.slice(0, 160) : "",
    ...(typeof search.candidate === "string" && /^company-candidate-[a-f0-9]{64}$/.test(search.candidate) ? { candidate: search.candidate } : {}),
    entity: typeof search.entity === "string" ? search.entity.slice(0, 300) : undefined,
    tab: screeningTabs.includes(search.tab as typeof screeningTabs[number]) ? search.tab as typeof screeningTabs[number] : "overview",
  }),
  component: lazyRouteComponent(() => import("./screens/ScreeningScreen"), "ScreeningScreen"),
});
const marketsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/markets",
  validateSearch: (search: Record<string, unknown>) => ({
    department: typeof search.department === "string" ? search.department.slice(0, 300) : undefined,
    municipality: typeof search.municipality === "string" ? search.municipality.slice(0, 300) : undefined,
  }),
  component: lazyRouteComponent(() => import("./screens/TerritoryScreen"), "TerritoryScreen"),
});
const investigationsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/investigations",
  validateSearch: (search: Record<string, unknown>) => ({
    q: typeof search.q === "string" ? search.q.slice(0, 500) : "",
    // Durable investigation deep links carry only opaque private identifiers, never scope text.
    ...(typeof search.investigation === "string" && /^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/.test(search.investigation) ? { investigation: search.investigation } : {}),
    ...(typeof search.run === "string" && /^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/.test(search.run) ? { run: search.run } : {}),
    ...(typeof search.tab === "string" && investigationTabs.includes(search.tab as typeof investigationTabs[number]) ? { tab: search.tab as typeof investigationTabs[number] } : {}),
  }),
  component: lazyRouteComponent(() => import("./screens/InvestigationScreen"), "InvestigationScreen"),
});
const sourcesRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/sources",
  validateSearch: (search: Record<string, unknown>) => ({
    q: typeof search.q === "string" ? search.q.slice(0, 160) : "DANE",
    asset: typeof search.asset === "string" ? search.asset.slice(0, 300) : undefined,
  }),
  component: lazyRouteComponent(() => import("./screens/SourcesScreen"), "SourcesScreen"),
});

const customersRoute = createRoute({ getParentRoute: () => rootRoute, path: "/customers", component: lazyRouteComponent(() => import("./screens/CustomersScreen"), "CustomersScreen") });
const suppliersRoute = createRoute({ getParentRoute: () => rootRoute, path: "/suppliers", component: lazyRouteComponent(() => import("./screens/SuppliersScreen"), "SuppliersScreen") });
const casesRoute = createRoute({ getParentRoute: () => rootRoute, path: "/cases", validateSearch: casesSearch, beforeLoad: legacyCaseRedirect, component: lazyRouteComponent(() => import("./screens/CasesScreen"), "CasesScreen") });
const scenariosRoute = createRoute({ getParentRoute: () => rootRoute, path: "/scenarios", validateSearch: scenarioSearch, component: lazyRouteComponent(() => import("./screens/ScenariosScreen"), "ScenariosScreen") });
const teamRoute = createRoute({ getParentRoute: () => rootRoute, path: "/team", component: lazyRouteComponent(() => import("./screens/TeamScreen"), "TeamScreen") });
const repeatedRoute = createRoute({ getParentRoute: () => rootRoute, path: "/work", validateSearch: workSearch, component: lazyRouteComponent(() => import("./screens/RepeatedWorkScreen"), "RepeatedWorkScreen") });
const changeRoute = createRoute({ getParentRoute: () => rootRoute, path: changeRoutePath, component: lazyRouteComponent(() => import("./screens/ChangeDetailScreen"), "ChangeDetailScreen") });
const policyRoute = createRoute({ getParentRoute: () => rootRoute, path: "/policies", component: lazyRouteComponent(() => import("./screens/PolicyScreen"), "PolicyScreen") });
const lifecycleRoute = createRoute({ getParentRoute: () => rootRoute, path: "/lifecycle", component: lazyRouteComponent(() => import("./screens/LifecycleScreen"), "LifecycleScreen") });
const sharedReportRoute = createRoute({ getParentRoute: () => rootRoute, path: "/shared", component: lazyRouteComponent(() => import("./screens/SharedReportScreen"), "SharedReportScreen") });
const identityRoute = createRoute({ getParentRoute: () => rootRoute, path: "/identity", validateSearch: (search: Record<string, unknown>) => ({ ...(typeof search.case_id === "string" && /^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/.test(search.case_id) ? { case_id: search.case_id } : {}) }), component: lazyRouteComponent(() => import("./screens/IdentityScreen"), "IdentityScreen") });
const integrationsRoute = createRoute({ getParentRoute: () => rootRoute, path: "/integrations", component: lazyRouteComponent(() => import("./screens/IntegrationsScreen"), "IntegrationsScreen") });
const reviewQueueRoute = createRoute({ getParentRoute: () => rootRoute, path: "/review-queue", component: lazyRouteComponent(() => import("./screens/ReviewQueueScreen"), "ReviewQueueScreen") });
const findingRoute = createRoute({ getParentRoute: () => rootRoute, path: findingRoutePath, validateSearch: findingSearch, component: lazyRouteComponent(() => import("./screens/FindingScreen"), "FindingScreen") });
const privateListsRoute = createRoute({ getParentRoute: () => rootRoute, path: "/lists", component: lazyRouteComponent(() => import("./screens/PrivateListsScreen"), "PrivateListsScreen") });
// Workspace productivity: stable case, opportunity, shortlist and draft deep links.
const caseRoute = createRoute({ getParentRoute: () => rootRoute, path: "/cases/$caseId", validateSearch: reportSearch, component: lazyRouteComponent(() => import("./screens/CaseDetailScreen"), "CaseDetailScreen") });
const caseOpportunityRoute = createRoute({ getParentRoute: () => rootRoute, path: "/cases/$caseId/opportunity", component: lazyRouteComponent(() => import("./screens/OpportunityScreen"), "OpportunityScreen") });
const caseShortlistRoute = createRoute({ getParentRoute: () => rootRoute, path: "/cases/$caseId/shortlist", component: lazyRouteComponent(() => import("./screens/ShortlistScreen"), "ShortlistScreen") });
const draftRoute = createRoute({ getParentRoute: () => rootRoute, path: "/drafts/$draftId", component: lazyRouteComponent(() => import("./screens/DraftScreen"), "DraftScreen") });
// Usage, support, source operations and meaning review (p05_0026-0027).
const usageRoute = createRoute({ getParentRoute: () => rootRoute, path: "/usage", component: lazyRouteComponent(() => import("./screens/UsageScreen"), "UsageScreen") });
const supportRoute = createRoute({ getParentRoute: () => rootRoute, path: "/support", component: lazyRouteComponent(() => import("./screens/SupportScreen"), "SupportScreen") });
const sourceOperationsRoute = createRoute({ getParentRoute: () => rootRoute, path: "/source-operations", component: lazyRouteComponent(() => import("./screens/SourceOperationsScreen"), "SourceOperationsScreen") });
const meaningReviewRoute = createRoute({ getParentRoute: () => rootRoute, path: "/meaning-review", validateSearch: (search: Record<string, unknown>) => ({ ...(typeof search.mapping === "string" && /^[\x21-\x7e]{1,300}$/.test(search.mapping) ? { mapping: search.mapping } : {}) }), component: lazyRouteComponent(() => import("./screens/MeaningReviewScreen"), "MeaningReviewScreen") });
// Documents, KYB requests and the external counterparty portal (p05_0020-0022).
const kybTemplatesRoute = createRoute({ getParentRoute: () => rootRoute, path: "/kyb-templates", component: lazyRouteComponent(() => import("./screens/KybTemplatesScreen"), "KybTemplatesScreen") });
const counterpartyRoute = createRoute({ getParentRoute: () => rootRoute, path: "/submit", component: lazyRouteComponent(() => import("./screens/CounterpartyPortalScreen"), "CounterpartyPortalScreen") });
const routeTree = rootRoute.addChildren([homeRoute, searchRoute, customersRoute, suppliersRoute, casesRoute, screeningRoute, marketsRoute, geoRoute, investigationsRoute, sourcesRoute, scenariosRoute, teamRoute, repeatedRoute, changeRoute, policyRoute, lifecycleRoute, sharedReportRoute, identityRoute, integrationsRoute, reviewQueueRoute, findingRoute, privateListsRoute, caseRoute, caseOpportunityRoute, caseShortlistRoute, draftRoute, usageRoute, supportRoute, sourceOperationsRoute, meaningReviewRoute, kybTemplatesRoute, counterpartyRoute]);

export const router = createRouter({ routeTree, defaultPreload: "intent", scrollRestoration: true });

declare module "@tanstack/react-router" {
  interface Register {
    router: typeof router;
  }
}
