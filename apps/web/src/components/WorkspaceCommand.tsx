import { useEffect, useState } from "react";
import { useNavigate } from "@tanstack/react-router";
import { Building2, Database, FolderOpen, Lightbulb, MapPinned, Search, SearchCode } from "lucide-react";
import { Command, CommandGroup, CommandInput, CommandItem, CommandList } from "./ui/command";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "./ui/dialog";
import { groupLabels, type SearchGroup, type SearchLink } from "../workspace-search";
import { searchRows, searchGroupNote } from "../workspace-search-results";
import { searchScopeNote, useWorkspaceSearch } from "../use-workspace-search";
export { SEARCH_DEBOUNCE_MS } from "../use-workspace-search";

const destinations = [
  { label: "Página de búsqueda", hint: "resultados agrupados y acceso privado", link: { to: "/search" } },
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

/** Typed global search: bounded groups per query, keyboard navigation and deep links. */
export function WorkspaceCommand() {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const { result, state, retry } = useWorkspaceSearch(query, open);
  const navigate = useNavigate();
  const text = query.trim();
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") { event.preventDefault(); setOpen(value => !value); }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  const go = (link: SearchLink | { to: Destination }) => {
    setOpen(false); setQuery("");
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
            <p className="command-scope" role="status" aria-live="polite">{searchScopeNote(query, state, result)}</p>
            {state === "failed" ? <CommandGroup heading="Búsqueda"><CommandItem value="retry" onSelect={retry}><Search />Reintentar la búsqueda</CommandItem></CommandGroup> : null}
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
  const note = searchGroupNote(group);
  return <CommandGroup heading={groupLabels[group.kind]}>
    {note ? <p className={`command-group-note${group.status !== "ok" ? " command-group-warning" : ""}`}>{note}</p> : null}
    {searchRows(group, query).map(row => <CommandItem key={row.key} value={`${group.kind}:${row.key}`} onSelect={() => onOpen(row.link)}><Icon /><span className="command-title">{row.title}</span><span className="command-hint">{row.detail}</span></CommandItem>)}
  </CommandGroup>;
}
