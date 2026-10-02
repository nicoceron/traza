import { searchLink, statusLabels, type SearchGroup, type SearchLink } from "./workspace-search";
import { kindLabels, labels } from "./workflows";

type SearchRow = { key: string; title: string; detail: string; link: SearchLink };

/** One presentation model keeps the palette and full page's labels/links aligned. */
export function searchRows(group: SearchGroup, query: string): SearchRow[] {
  switch (group.kind) {
    case "companies": return group.items.map(item => ({ key: item.candidate_id, title: item.name, detail: `NIT ${item.identifier_masked} · observación fuente`, link: searchLink({ kind: "companies", item }, query) }));
    case "territories": return group.items.map(item => ({ key: item.geography_id, title: item.name, detail: `${item.level === "department" ? "Departamento" : "Municipio"} · DIVIPOLA ${item.code}`, link: searchLink({ kind: "territories", item }, query) }));
    case "questions": return group.items.map(item => ({ key: item.capability_id, title: item.title, detail: item.limitation, link: searchLink({ kind: "questions", item }, query) }));
    case "cases": return group.items.map(item => ({ key: item.case_id, title: item.title, detail: `${item.kind === "case" ? "Caso" : kindLabels[item.kind]} · ${labels[item.status] ?? item.status}`, link: searchLink({ kind: "cases", item }, query) }));
    case "sources": return group.items.map(item => ({ key: item.asset_id, title: item.title, detail: `${item.publisher_name ?? item.source_system_id} · metadatos, no respuesta`, link: searchLink({ kind: "sources", item }, query) }));
  }
}

export function searchGroupNote(group: SearchGroup) {
  if (group.status !== "ok") return statusLabels[group.status];
  return [
    group.items.length ? group.truncated ? `Se muestran ${group.items.length}; acota la búsqueda para ver otros.` : "" : "Sin coincidencias en este grupo para la consulta exacta.",
    group.kind === "companies" && group.partial ? "Búsqueda parcial: una fuente del directorio no respondió." : "",
  ].filter(Boolean).join(" ");
}
