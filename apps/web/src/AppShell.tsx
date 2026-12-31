import { screenVisit } from "./measurement";
import { Link, Outlet, useRouterState } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import {
  Building2,
  Database,
  Gauge,
  Landmark,
  LifeBuoy,
  Menu,
  MapPinned,
  SearchCode,
  ShieldCheck,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import { api, publicReadOptions } from "./api";
import type { HealthReady } from "./models";
import { AccountNotice } from "./components/Subscription";
import { WorkspaceCommand } from "./components/WorkspaceCommand";
import { PrivateWorkspaceProvider, usePrivateWorkspace } from "./components/PrivateWorkspace";
import { EvidenceInspectorProvider } from "./components/EvidenceInspector";
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetDescription, SheetTrigger } from "./components/ui/sheet";

// Grouped by what the analyst is doing: deciding, working a queue, reading context,
// or administering the workspace. Order within a group is the expected frequency of use.
const navigationGroups = [
  {
    id: "decisions",
    label: "Decisiones",
    items: [
      { to: "/", label: "Inicio", icon: Landmark },
      { to: "/search", label: "Buscar", icon: SearchCode },
      { to: "/customers", label: "Encontrar clientes", icon: SearchCode },
      { to: "/suppliers", label: "Buscar proveedores", icon: Building2 },
      { to: "/screening", label: "Revisar relación", icon: ShieldCheck },
      { to: "/cases", label: "Casos", icon: Database },
    ],
  },
  {
    id: "work",
    label: "Trabajo",
    items: [
      { to: "/review-queue", label: "Cola de revisión", icon: ShieldCheck },
      { to: "/work", label: "Trabajo recurrente", icon: Database },
      { to: "/investigations", label: "Investigaciones", icon: SearchCode },
      { to: "/identity", label: "Resolver identidad", icon: ShieldCheck },
    ],
  },
  {
    id: "context",
    label: "Contexto y evidencia",
    items: [
      { to: "/markets", label: "Territorio y mercado", icon: Building2 },
      { to: "/geo", label: "Geo Analytics", icon: MapPinned },
      { to: "/scenarios", label: "Escenarios", icon: Building2 },
      { to: "/sources", label: "Explorar fuentes", icon: Database },
    ],
  },
  {
    id: "administration",
    label: "Administración",
    items: [
      { to: "/suscripcion", label: "Suscripción", icon: Gauge },
      { to: "/team", label: "Equipo y acceso", icon: ShieldCheck },
      { to: "/policies", label: "Políticas de revisión", icon: ShieldCheck },
      { to: "/lists", label: "Listas privadas", icon: ShieldCheck },
      { to: "/kyb-templates", label: "Plantillas KYB", icon: ShieldCheck },
      { to: "/integrations", label: "Integraciones y API", icon: Database },
      { to: "/usage", label: "Uso y presupuesto", icon: Gauge },
      { to: "/source-operations", label: "Operación de fuentes", icon: Database },
      { to: "/meaning-review", label: "Revisión de significado", icon: ShieldCheck },
      { to: "/lifecycle", label: "Retención e informes", icon: ShieldCheck },
      { to: "/support", label: "Soporte y estado", icon: LifeBuoy },
    ],
  },
] as const;

export function AppShell() {
  // The external counterparty portal renders without workspace navigation, health
  // probes or private-session providers: a capability holder sees only its request.
  const external = useRouterState({ select: state => state.location.pathname === "/submit" });
  return external ? <ExternalShell /> : <PrivateWorkspaceProvider><WorkspaceShell /></PrivateWorkspaceProvider>;
}

function ExternalShell() {
  return <div className="external-shell"><header className="external-header"><div className="brand-mark" aria-hidden="true">T</div><strong>Traza · Solicitud privada</strong></header><main id="main-content" className="page" tabIndex={-1}><Outlet /></main></div>;
}

function WorkspaceAccount() {
  const { session, disconnect } = usePrivateWorkspace();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  if (!session) return <Link className="button button-secondary" to="/cases">Mi espacio</Link>;
  return <div className="workspace-account">
    <span title={session.principal.tenant_id ?? undefined}>{session.principal.tenant_id}</span>
    <button type="button" className="button button-secondary" disabled={busy} onClick={() => {
      setBusy(true); setFailed(false);
      void disconnect().catch(() => setFailed(true)).finally(() => setBusy(false));
    }}>{busy ? "Cerrando…" : "Cerrar sesión"}</button>
    {failed ? <span role="alert">No se pudo cerrar la sesión. Vuelve a intentarlo.</span> : null}
  </div>;
}

const publicNavigation = new Set(["/", "/search", "/customers", "/suppliers", "/screening", "/cases", "/markets", "/sources", "/suscripcion", "/support"]);
const operatorNavigation = new Set(["/source-operations", "/meaning-review"]);

function WorkspaceShell() {
  const page = useRouterState({select: state => state.location.pathname});
  useEffect(() => {
    const visit = () => screenVisit(page);
    visit();
    document.addEventListener("visibilitychange",visit);
    return () => document.removeEventListener("visibilitychange",visit);
  }, [page]);
  const { session } = usePrivateWorkspace();
  const visibleLink = (item: { to: string }) => session
    ? Boolean(session.token) || !operatorNavigation.has(item.to)
    : publicNavigation.has(item.to);
  const [mobileOpen, setMobileOpen] = useState(false);
  const health = useQuery({
    queryKey: ["health", "ready"],
    queryFn: () => api.healthReady<HealthReady>(publicReadOptions("public_health")),
    refetchInterval: 60_000,
    retry: 1,
  });
  const [slowStart, setSlowStart] = useState(false);
  useEffect(() => {
    if (!health.isPending) return;
    const timer = window.setTimeout(() => setSlowStart(true), 4000);
    return () => window.clearTimeout(timer);
  }, [health.isPending]);
  useEffect(() => {
    const media = window.matchMedia("(min-width: 821px)");
    const closeOnDesktop = () => { if (media.matches) setMobileOpen(false); };
    media.addEventListener("change", closeOnDesktop);
    return () => media.removeEventListener("change", closeOnDesktop);
  }, []);
  const sidebarContent = <>
        <div className="brand-block">
          <div className="brand-mark" aria-hidden="true">T</div>
          <div>
            <strong>Traza</strong>
            <span>Inteligencia pública colombiana</span>
          </div>
          <button className="icon-button sidebar-close" onClick={() => setMobileOpen(false)} aria-label="Cerrar navegación">
            <X size={18} />
          </button>
        </div>
        <nav className="primary-nav" aria-label="Navegación principal">
          {navigationGroups.filter(group => group.items.some(visibleLink)).map(group => (
            <div key={group.id} className="nav-group" role="group" aria-labelledby={`nav-group-${group.id}`}>
              <span id={`nav-group-${group.id}`} className="nav-section-label">{group.label}</span>
              {group.items.filter(visibleLink).map(item => (
                <Link
                  key={item.to}
                  to={item.to}
                  activeOptions={{ exact: item.to === "/" }}
                  activeProps={{ className: "nav-link nav-link-active" }}
                  inactiveProps={{ className: "nav-link" }}
                  onClick={() => setMobileOpen(false)}
                >
                  <item.icon size={18} aria-hidden="true" />
                  <span>{item.label}</span>
                </Link>
              ))}
            </div>
          ))}
        </nav>
        <div className="sidebar-status">
          <div className="status-line">
            <span className={`status-dot ${health.data?.ready ? "status-ready" : health.isError ? "status-error" : ""}`} />
            <strong>{health.data?.ready ? "Servicio conectado" : health.isError ? "Servicio no disponible" : "Verificando conexión"}</strong>
          </div>
          <span>Traza · fuentes públicas</span>
        </div>
</>;
  return (
    <EvidenceInspectorProvider><Sheet open={mobileOpen} onOpenChange={setMobileOpen}><div className="app-shell">
      <a className="skip-link" href="#main-content">Saltar al contenido</a>
      <aside className="sidebar">{sidebarContent}</aside>
      <div className="app-main">
        <header className="workspace-header"><span className="workspace-breadcrumb">Traza <span>/</span> Decisiones con evidencia</span><WorkspaceCommand /><WorkspaceAccount /></header>
        <header className="mobile-header">
          <SheetTrigger asChild><button className="icon-button" aria-label="Abrir navegación"><Menu size={20} /></button></SheetTrigger>
          <div className="mobile-brand">Traza</div>
          <WorkspaceAccount />
        </header>
        <main id="main-content" className="page" tabIndex={-1}>
          {slowStart && health.isPending ? <div className="plan-notice" role="status">
            Estamos conectando los servicios de consulta y acceso. Puedes seguir explorando sin recargar.
          </div> : null}
          {health.isError && !health.data ? <div className="plan-notice" role="alert">
            No pudimos confirmar la conexión. Si guardaste cambios, revisa tu espacio antes de volver a enviarlos.
            <button type="button" className="button button-secondary" disabled={health.isFetching} onClick={() => void health.refetch()}>Comprobar conexión</button>
          </div> : null}
          <AccountNotice />
          <Outlet />
          <footer className="plan-fine"><Link to="/terminos" hash="fuentes">Fuentes, créditos y licencias</Link></footer>
        </main>
      </div>
    </div><SheetContent side="left" showCloseButton={false} className="mobile-navigation"><SheetHeader className="sr-only"><SheetTitle>Navegación</SheetTitle><SheetDescription>Espacios de análisis y fuentes públicas.</SheetDescription></SheetHeader>{sidebarContent}</SheetContent></Sheet></EvidenceInspectorProvider>
  );
}
