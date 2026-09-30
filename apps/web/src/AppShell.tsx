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
import { Badge } from "./components/ui";
import { WorkspaceCommand } from "./components/WorkspaceCommand";
import { PrivateWorkspaceProvider } from "./components/PrivateWorkspace";
import { EvidenceInspectorProvider } from "./components/EvidenceInspector";
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetDescription, SheetTrigger } from "./components/ui/sheet";

const navigation = [
  { to: "/", label: "Inicio", icon: Landmark },
  { to: "/customers", label: "Encontrar clientes", icon: SearchCode },
  { to: "/suppliers", label: "Buscar proveedores", icon: Building2 },
  { to: "/screening", label: "Revisar relación", icon: ShieldCheck },
  { to: "/cases", label: "Casos", icon: Database },
  { to: "/markets", label: "Territorio y mercado", icon: Building2 },
  { to: "/geo", label: "Geo Analytics", icon: MapPinned },
  { to: "/scenarios", label: "Escenarios", icon: Building2 },
  { to: "/investigations", label: "Investigar", icon: SearchCode },
  { to: "/sources", label: "Explorar fuentes", icon: Database },
  { to: "/review-queue", label: "Cola de revisión", icon: ShieldCheck },
  { to: "/work", label: "Trabajo recurrente", icon: Database },
  { to: "/identity", label: "Resolver identidad", icon: ShieldCheck },
  { to: "/integrations", label: "Integraciones y API", icon: Database },
  { to: "/team", label: "Equipo y acceso", icon: ShieldCheck },
  { to: "/policies", label: "Políticas de revisión", icon: ShieldCheck },
  { to: "/lifecycle", label: "Retención e informes", icon: ShieldCheck },
  { to: "/lists", label: "Listas privadas", icon: ShieldCheck },
  { to: "/support", label: "Soporte y estado", icon: LifeBuoy },
  { to: "/usage", label: "Uso y presupuesto", icon: Gauge },
  { to: "/source-operations", label: "Operación de fuentes", icon: Database },
  { to: "/meaning-review", label: "Revisión de significado", icon: ShieldCheck },
  { to: "/kyb-templates", label: "Plantillas KYB", icon: ShieldCheck },
] as const;

const administrationPaths = new Set<string>(["/integrations", "/team", "/policies", "/lifecycle", "/lists", "/usage", "/source-operations", "/meaning-review", "/kyb-templates"]);

export function AppShell() {
  // The external counterparty portal renders without workspace navigation, health
  // probes or private-session providers: a capability holder sees only its request.
  const external = useRouterState({ select: state => state.location.pathname === "/submit" });
  return external ? <ExternalShell /> : <WorkspaceShell />;
}

function ExternalShell() {
  return <div className="external-shell"><header className="external-header"><div className="brand-mark" aria-hidden="true">C</div><strong>CPDI · Solicitud privada</strong></header><main id="main-content" className="page" tabIndex={-1}><Outlet /></main></div>;
}

function WorkspaceShell() {
  const [mobileOpen, setMobileOpen] = useState(false);
  const health = useQuery({
    queryKey: ["health", "ready"],
    queryFn: () => api.healthReady<HealthReady>(publicReadOptions("public_health")),
    refetchInterval: 60_000,
    retry: 1,
  });
  useEffect(() => {
    const media = window.matchMedia("(min-width: 821px)");
    const closeOnDesktop = () => { if (media.matches) setMobileOpen(false); };
    media.addEventListener("change", closeOnDesktop);
    return () => media.removeEventListener("change", closeOnDesktop);
  }, []);
  const sidebarContent = <>
        <div className="brand-block">
          <div className="brand-mark" aria-hidden="true">C</div>
          <div>
            <strong>CPDI</strong>
            <span>Inteligencia pública colombiana</span>
          </div>
          <button className="icon-button sidebar-close" onClick={() => setMobileOpen(false)} aria-label="Cerrar navegación">
            <X size={18} />
          </button>
        </div>
        <nav className="primary-nav" aria-label="Navegación principal">
          <span className="nav-section-label">Decisiones</span>
          {navigation.slice(0, 5).map((item) => (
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
          <span className="nav-section-label nav-section-secondary">Contexto y evidencia</span>
          {navigation.slice(5).filter(item => !administrationPaths.has(item.to)).map((item) => (
            <Link
              key={item.to}
              to={item.to}
              activeProps={{ className: "nav-link nav-link-active" }}
              inactiveProps={{ className: "nav-link" }}
              onClick={() => setMobileOpen(false)}
            >
              <item.icon size={18} aria-hidden="true" />
              <span>{item.label}</span>
            </Link>
          ))}
          <span className="nav-section-label nav-section-secondary">Administración</span>
          {navigation.filter(item => administrationPaths.has(item.to)).map(item => <Link key={item.to} to={item.to} activeProps={{ className: "nav-link nav-link-active" }} inactiveProps={{ className: "nav-link" }} onClick={() => setMobileOpen(false)}><item.icon size={18} aria-hidden="true" /><span>{item.label}</span></Link>)}
        </nav>
        <div className="sidebar-status">
          <div className="status-line">
            <span className={`status-dot ${health.data?.ready ? "status-ready" : health.isError ? "status-error" : ""}`} />
            <strong>{health.data?.ready ? "Datos disponibles" : health.isError ? "Servicio no disponible" : "Verificando conexión"}</strong>
          </div>
          <span>Espacio local · fuentes públicas</span>
        </div>
</>;
  return (
    <PrivateWorkspaceProvider><EvidenceInspectorProvider><Sheet open={mobileOpen} onOpenChange={setMobileOpen}><div className="app-shell">
      <a className="skip-link" href="#main-content">Saltar al contenido</a>
      <aside className="sidebar">{sidebarContent}</aside>
      <div className="app-main">
        <header className="workspace-header"><span className="workspace-breadcrumb">CPDI <span>/</span> Decisiones con evidencia</span><WorkspaceCommand /><Badge tone="info">Consultas públicas · casos con credencial</Badge></header>
        <header className="mobile-header">
          <SheetTrigger asChild><button className="icon-button" aria-label="Abrir navegación"><Menu size={20} /></button></SheetTrigger>
          <div className="mobile-brand">CPDI</div>
          <Badge tone={health.data?.ready ? "success" : "warning"}>{health.data?.ready ? "Listo" : "Local"}</Badge>
        </header>
        <main id="main-content" className="page" tabIndex={-1}>
          <Outlet />
        </main>
      </div>
    </div><SheetContent side="left" showCloseButton={false} className="mobile-navigation"><SheetHeader className="sr-only"><SheetTitle>Navegación</SheetTitle><SheetDescription>Espacios de análisis y fuentes públicas.</SheetDescription></SheetHeader>{sidebarContent}</SheetContent></Sheet></EvidenceInspectorProvider></PrivateWorkspaceProvider>
  );
}
