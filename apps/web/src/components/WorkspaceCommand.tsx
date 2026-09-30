import { useEffect, useState } from "react";
import { useNavigate } from "@tanstack/react-router";
import { Building2, Database, MapPinned, Search, SearchCode } from "lucide-react";
import { CommandDialog, CommandInput, CommandList, CommandEmpty, CommandGroup, CommandItem } from "./ui/command";

export function WorkspaceCommand() {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const navigate = useNavigate();
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") { event.preventDefault(); setOpen(value => !value); }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  const company = () => { setOpen(false); void navigate({ to: "/screening", search: { q: query.trim().slice(0, 160), entity: undefined, tab: "overview" } }); };
  return <>
    <button className="workspace-search" onClick={() => setOpen(true)}><Search size={16} /><span>Buscar en el espacio de trabajo</span><kbd>⌘ K</kbd></button>
    <CommandDialog open={open} onOpenChange={setOpen} title="Buscar y navegar" description="Elige un flujo o busca una empresa o fuente pública.">
      <CommandInput placeholder="Empresa, fuente o destino…" value={query} onValueChange={setQuery} />
      <CommandList>
        <CommandEmpty>Sin destinos coincidentes.</CommandEmpty>
        {query.trim().length >= 2 ? <CommandGroup heading="Buscar información pública">
          <CommandItem value={`empresa ${query}`} onSelect={company}><Building2 />Buscar empresa: {query}</CommandItem>
          <CommandItem value={`fuente ${query}`} onSelect={() => { setOpen(false); void navigate({ to: "/sources", search: { q: query.slice(0, 160), asset: undefined } }); }}><Database />Buscar fuente: {query}</CommandItem>
        </CommandGroup> : null}
        <CommandGroup heading="Espacios de análisis">
          <CommandItem onSelect={() => { setOpen(false); void navigate({ to: "/geo", search: { tab: "map", layer: "census" } }); }}><MapPinned />Geo Analytics · mapas y fuentes pendientes</CommandItem>
          <CommandItem onSelect={() => { setOpen(false); void navigate({ to: "/customers" }); }}><SearchCode />Encontrar clientes</CommandItem>
          <CommandItem onSelect={() => { setOpen(false); void navigate({ to: "/suppliers" }); }}><Building2 />Buscar proveedores</CommandItem>
          <CommandItem onSelect={() => { setOpen(false); void navigate({ to: "/screening", search: { q: "", entity: undefined, tab: "overview" } }); }}><Building2 />Revisar relación · Empresa 360</CommandItem>
          <CommandItem onSelect={() => { setOpen(false); void navigate({ to: "/cases" }); }}><Database />Casos</CommandItem>
          <CommandItem onSelect={() => { setOpen(false); void navigate({ to: "/markets", search: { department: undefined, municipality: undefined } }); }}><MapPinned />Territorio y mercado</CommandItem>
          <CommandItem onSelect={() => { setOpen(false); void navigate({ to: "/investigations", search: { q: "" } }); }}><SearchCode />Investigaciones</CommandItem>
        </CommandGroup>
      </CommandList>
    </CommandDialog>
  </>;
}
