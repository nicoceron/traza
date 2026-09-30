import { useEffect, useRef, useState } from "react";
import { useNavigate } from "@tanstack/react-router";
import { Building2, Database, FileSearch, FolderOpen, Lightbulb, MapPinned, Search, SearchCode } from "lucide-react";
import { Command, CommandGroup, CommandInput, CommandItem, CommandList } from "./ui/command";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "./ui/dialog";
import { usePrivateWorkspace } from "./PrivateWorkspace";
import { groupLabels, searchLink, searchWorkspace, statusLabels, type SearchGroup, type SearchLink, type WorkspaceSearch } from "../workspace-search";
import { kindLabels, labels } from "../workflows";

const destinations = [
  { label: "Inicio", hint: "trabajo asignado y reciente", link: { to: "/" } },
  { label: "Encontrar clientes", hint: "compradores públicos", link: { to: "/customers" } },
  { label: "Buscar proveedores", hint: "identidad por razón social o NIT", link: { to: "/suppliers" } },
  { label: "Revisar relación", hint: "organización seleccionada", link: { to: "/screening" } },
  { label: "Casos", hint: "biblioteca y borradores", link: { to: "/cases" } },
  { label: "Cola de revisión", hint: "pendientes asignados", link: { to: "/review-queue" } },
  { label: "Territorio y mercado", hint: "contexto DANE", link: { to: "/markets" } },
  { label: "Investigaciones", hint: "preguntas soportadas", link: { to: "/investigations" } },
  { label: "Explorar fuentes", hint: "catálogo y cobertura", link: { to: "/sources" } },
] as const;
type Destination = (typeof destinations)[number]["link"]["to"];
const icons = { companies: Building2, territories: MapPinned, questions: Lightbulb, cases: FolderOpen, sources: Database };
const fold = (value: string) => value.normalize("NFKD").replace(/\p{Diacritic}/gu, "").toLowerCase();
export const SEARCH_DEBOUNCE_MS = 300;

/** Typed global search: bounded groups per query, keyboard navigation and deep links. */
export function WorkspaceCommand() {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<WorkspaceSearch | null>(null);
  const [state, setState] = useState<"idle" | "loading" | "failed">("idle");
  const [attempt, setAttempt] = useState(0);
  const navigate = useNavigate();
  const { session } = usePrivateWorkspace();
  const controller = useRef<AbortController | null>(null);
  const text = query.trim();
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") { event.preventDefault(); setOpen(value => !value); }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => {
    controller.current?.abort(); setResult(null);
    if (!open || text.length < 2) { setState("idle"); return; }
    setState("loading");
    const abort = new AbortController(); controller.current = abort;
    const timer = setTimeout(() => {
      void searchWorkspace(text, session ? { token: session.token } : null, abort.signal).then(value => {
        // A late response for an edited query never replaces the current scope.
        if (!abort.signal.aborted && value.query === text) { setResult(value); setState("idle"); }
      }).catch(() => { if (!abort.signal.aborted) setState("failed"); });
    }, SEARCH_DEBOUNCE_MS);
    return () => { clearTimeout(timer); abort.abort(); };
  }, [text, open, session, attempt]);
  const go = (link: SearchLink | { to: Destination }) => {
    setOpen(false);
    switch (link.to) {
      case "/screening": return void navigate({ to: "/screening", search: "search" in link ? link.search : { q: "", entity: undefined, tab: "overview" } });
      case "/markets": return void navigate({ to: "/markets", search: "search" in link ? link.search : { department: undefined, municipality: undefined } });
      case "/sources": return void navigate({ to: "/sources", search: "search" in link ? link.search : { q: "", asset: undefined } });
      case "/investigations": return void navigate({ to: "/investigations", search: "search" in link ? link.search : { q: "" } });
      case "/cases/$caseId": return void navigate({ to: "/cases/$caseId", params: (link as { params: { caseId: string } }).params });
      case "/cases/$caseId/opportunity": return void navigate({ to: "/cases/$caseId/opportunity", params: (link as { params: { caseId: string } }).params });
      case "/cases/$caseId/shortlist": return void navigate({ to: "/cases/$caseId/shortlist", params: (link as { params: { caseId: string } }).params });
      case "/cases": return void navigate({ to: "/cases", search: {} });
      default: return void navigate({ to: link.to });
    }
  };
  const shown = destinations.filter(item => !text || fold(`${item.label} ${item.hint}`).includes(fold(text)));
  return <>
    <button className="workspace-search" onClick={() => setOpen(true)} aria-keyshortcuts="Meta+K Control+K"><Search size={16} /><span>Buscar empresas, territorios, preguntas, casos y fuentes</span><kbd>⌘ K</kbd></button>
    <Dialog open={open} onOpenChange={value => { setOpen(value); if (!value) setQuery(""); }}>
      <DialogContent className="workspace-command overflow-hidden p-0" showCloseButton={false}>
        <DialogHeader className="sr-only"><DialogTitle>Buscar en el espacio de trabajo</DialogTitle><DialogDescription>Resultados agrupados por tipo y permiso. Usa las flechas para moverte e Intro para abrir.</DialogDescription></DialogHeader>
        <Command shouldFilter={false} loop label="Buscar en el espacio de trabajo">
          <CommandInput placeholder="Empresa, NIT, municipio, pregunta, caso o fuente…" value={query} onValueChange={setQuery} maxLength={120} />
          <CommandList className="workspace-command-list">
            <p className="command-scope" role="status" aria-live="polite">{text.length < 2 ? "Escribe al menos dos caracteres para buscar." : state === "loading" ? "Buscando por grupos acotados…" : state === "failed" ? "La búsqueda no respondió. No significa que no existan resultados." : result ? result.scope === "private" ? "Incluye los casos que tu acceso permite ver." : "Solo grupos públicos. Inicia sesión para buscar también en los casos de tu organización." : ""}</p>
            {state === "failed" ? <CommandGroup heading="Búsqueda"><CommandItem value="retry" onSelect={() => setAttempt(value => value + 1)}><Search />Reintentar la búsqueda</CommandItem></CommandGroup> : null}
            {result?.groups.map(group => <ResultGroup key={group.kind} group={group} query={result.query} onOpen={go} />)}
            {shown.length ? <CommandGroup heading="Ir a">{shown.map(item => <CommandItem key={item.link.to} value={`destination:${item.link.to}`} onSelect={() => go(item.link)}><SearchCode />{item.label}<span className="command-hint">{item.hint}</span></CommandItem>)}</CommandGroup> : null}
          </CommandList>
        </Command>
      </DialogContent>
    </Dialog>
  </>;
}

function ResultGroup({ group, query, onOpen }: { group: SearchGroup; query: string; onOpen: (link: SearchLink) => void }) {
  const Icon = icons[group.kind];
  const note = group.status !== "ok" ? statusLabels[group.status] : !group.items.length ? "Sin coincidencias en este grupo para la consulta exacta." : group.truncated ? `Se muestran ${group.items.length}; acota la búsqueda para ver otros.` : group.kind === "companies" && group.partial ? "Búsqueda parcial: una fuente del directorio no respondió." : "";
  return <CommandGroup heading={groupLabels[group.kind]}>
    {note ? <p className={`command-group-note${group.status !== "ok" ? " command-group-warning" : ""}`}>{note}</p> : null}
    {group.kind === "companies" ? group.items.map(item => <CommandItem key={item.candidate_id} value={`companies:${item.candidate_id}`} onSelect={() => onOpen(searchLink({ kind: "companies", item }, query))}><Icon /><span className="command-title">{item.name}</span><span className="command-hint">NIT {item.identifier_masked} · observación fuente</span></CommandItem>) : null}
    {group.kind === "territories" ? group.items.map(item => <CommandItem key={item.geography_id} value={`territories:${item.geography_id}`} onSelect={() => onOpen(searchLink({ kind: "territories", item }, query))}><Icon /><span className="command-title">{item.name}</span><span className="command-hint">{item.level === "department" ? "Departamento" : "Municipio"} · DIVIPOLA {item.code}</span></CommandItem>) : null}
    {group.kind === "questions" ? group.items.map(item => <CommandItem key={item.capability_id} value={`questions:${item.capability_id}`} onSelect={() => onOpen(searchLink({ kind: "questions", item }, query))}><Icon /><span className="command-title">{item.title}</span><span className="command-hint">{item.limitation}</span></CommandItem>) : null}
    {group.kind === "cases" ? group.items.map(item => <CommandItem key={item.case_id} value={`cases:${item.case_id}`} onSelect={() => onOpen(searchLink({ kind: "cases", item }, query))}><Icon /><span className="command-title">{item.title}</span><span className="command-hint">{item.kind === "case" ? "Caso" : kindLabels[item.kind]} · {labels[item.status] ?? item.status}</span></CommandItem>) : null}
    {group.kind === "sources" ? group.items.map(item => <CommandItem key={item.asset_id} value={`sources:${item.asset_id}`} onSelect={() => onOpen(searchLink({ kind: "sources", item }, query))}><FileSearch /><span className="command-title">{item.title}</span><span className="command-hint">{item.publisher_name ?? item.source_system_id} · metadatos, no respuesta</span></CommandItem>) : null}
  </CommandGroup>;
}
