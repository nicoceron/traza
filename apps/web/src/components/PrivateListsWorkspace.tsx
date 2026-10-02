import { Link } from "@tanstack/react-router";
import { createColumnHelper, tableFeatures, useTable, type ColumnDef, type RowData } from "@tanstack/react-table";
import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { z } from "zod";
import { privateCaseRequest } from "../private-cases";
import { affectedCases, codeLabels, entryHistory, exportVersion, importFields, listErrorText, listHistory, listLists, listVersions, mutateList, pendingList, previewImport, purposes, readCsvFile, readList, reconcileList, searchEntries, stateLabels, type EntryDraft, type ImportField, type ImportPreview, type ListCommand, type ListEntry, type ListMetadata, type ListVersion, type PrivateList } from "../private-lists";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "./PrivateWorkspace";
import { PrivateListRetention } from "./PrivateListRetention";
import { Badge, CoverageNotice, EmptyState, ErrorState, LoadingState, Panel } from "./ui";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "./ui/tabs";

const features = tableFeatures({});
type Affected = Awaited<ReturnType<typeof affectedCases>>["items"][number];
const allowed = (permissions: string[], action: string) => permissions.includes("*") || permissions.includes(action);
const today = () => new Date().toISOString().slice(0, 10);
const describe = (failure: unknown) => { const code = failure instanceof Error ? failure.message : "PRIVATE_OPERATION_FAILED"; return new Error(listErrorText[code] ?? (/^[A-Z_0-9]+$/.test(code) ? `No se pudo completar la operación (${code}).` : code)); };
const emptyDraft = (): EntryDraft => ({ identifier: "", primary_name: "", aliases: [], category: "", private_note: "", source_reference: "", valid_until: "" });
const freshMetadata = (owner: string): ListMetadata => ({ name: "", purpose_code: "counterparty_review", legal_basis: "", owner_id: owner, review_cadence_days: 90, retain_until: "" });

/** Keyboard-reachable, horizontally scrollable TanStack table; no hover-only content. */
function Grid<T extends RowData>({ label, data, columns, rowId }: { label: string; data: T[]; columns: ColumnDef<typeof features, T, any>[]; rowId: (row: T) => string }) {
  const table = useTable({ features, columns, data, getRowId: rowId });
  return <div className="table-scroll" role="region" aria-label={label} tabIndex={0}><table className="data-table"><caption className="sr-only">{label}</caption>
    <thead>{table.getHeaderGroups().map(group => <tr key={group.id}>{group.headers.map(header => <th key={header.id} scope="col">{header.isPlaceholder ? null : <table.FlexRender header={header} />}</th>)}</tr>)}</thead>
    <tbody>{table.getRowModel().rows.map(row => <tr key={row.id}>{row.getAllCells().map(cell => <td key={cell.id}><table.FlexRender cell={cell} /></td>)}</tr>)}</tbody>
  </table></div>;
}

function Field({ label, children, wide = false }: { label: string; children: ReactNode; wide?: boolean }) { return <label className={wide ? "work-field work-wide" : "work-field"}>{label}{children}</label>; }

function MetadataFields({ value, onChange, members, purposeLocked }: { value: ListMetadata; onChange: (next: ListMetadata) => void; members: string[]; purposeLocked: boolean }) {
  const set = <K extends keyof ListMetadata>(key: K, next: ListMetadata[K]) => onChange({ ...value, [key]: next });
  return <>
    <Field label="Nombre de la lista"><input required minLength={3} maxLength={120} value={value.name} onChange={event => set("name", event.target.value)} /></Field>
    <Field label="Propósito (no cambia después de crearla)"><select value={value.purpose_code} disabled={purposeLocked} onChange={event => set("purpose_code", event.target.value as ListMetadata["purpose_code"])}>{Object.entries(purposes).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></Field>
    <Field label="Base legal y fundamento de uso" wide><textarea required minLength={10} maxLength={1000} rows={3} value={value.legal_basis} onChange={event => set("legal_basis", event.target.value)} /></Field>
    <Field label="Responsable"><select value={value.owner_id} onChange={event => set("owner_id", event.target.value)}>{[...new Set([value.owner_id, ...members])].map(member => <option key={member} value={member}>{member}</option>)}</select></Field>
    <Field label="Revisión por el responsable cada (días)"><input required type="number" min={7} max={730} value={value.review_cadence_days} onChange={event => set("review_cadence_days", Number(event.target.value))} /></Field>
    <Field label="Conservar hasta (inclusive)"><input required type="date" min={today()} value={value.retain_until} onChange={event => set("retain_until", event.target.value)} /></Field>
  </>;
}

export function PrivateListsWorkspace() {
  const { session } = usePrivateWorkspace();
  return <><PrivateWorkspaceAccess />{session?.principal.tenant_id ? <ListsStudio key={`${session.principal.tenant_id}:${session.principal.principal_id}:${session.token}:${session.expiresAt}:${session.principal.permissions.join(",")}`} token={session.token} tenant={session.principal.tenant_id} actor={session.principal.principal_id} permissions={session.principal.permissions} /> : null}</>;
}

function ListsStudio({ token, tenant, actor, permissions }: { token: string; tenant: string; actor: string; permissions: string[] }) {
  const canRead = allowed(permissions, "private_list:read"), canManage = allowed(permissions, "private_list:manage");
  const [lists, setLists] = useState<PrivateList[] | null>(null), [cursor, setCursor] = useState<string | null>(null);
  const [selected, setSelected] = useState<PrivateList | null>(null), [members, setMembers] = useState<string[]>([actor]);
  const [draft, setDraft] = useState(() => freshMetadata(actor)), [reason, setReason] = useState(""), [creating, setCreating] = useState(false);
  const [busy, setBusy] = useState(false), [error, setError] = useState<Error | null>(null), [message, setMessage] = useState("");
  const [pending, setPending] = useState(() => pendingList(tenant, actor)), [stale, setStale] = useState(false);
  const epoch = useRef(0), locked = useRef(false), mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => {
    let current = true;
    if (canRead) void listLists(token, tenant).then(page => { if (current) { setLists(page.items); setCursor(page.next_cursor); } }).catch(failure => { if (current) { setLists([]); setError(describe(failure)); } });
    if (canManage) void privateCaseRequest(token, "/v1/workspace/members").then(raw => { if (current) setMembers(z.object({ items: z.array(z.object({ principal_id: z.string() })) }).parse(raw).items.map(item => item.principal_id)); }).catch(() => {});
    return () => { current = false; epoch.current += 1; };
  }, [token, tenant, canRead, canManage]);
  async function operate(action: () => Promise<void>) {
    if (locked.current) return; locked.current = true; const generation = epoch.current;
    setBusy(true); setError(null); setMessage("");
    try { await action(); }
    catch (failure) { if (generation === epoch.current) { setStale(failure instanceof Error && failure.message === "PRIVATE_LIST_VERSION_CONFLICT"); setError(describe(failure)); } }
    finally { locked.current = false; if (generation === epoch.current) { setBusy(false); setPending(pendingList(tenant, actor)); } }
  }
  function accept(value: PrivateList) { setSelected(value); setStale(false); setLists(prior => prior ? [...prior.filter(item => item.list_id !== value.list_id), value].sort((a, b) => a.list_id.localeCompare(b.list_id)) : [value]); }
  const run = (command: ListCommand) => mutateList(token, tenant, actor, command, () => mounted.current);
  const helper = createColumnHelper<typeof features, PrivateList>();
  const columns = useMemo(() => helper.columns([
    helper.accessor(row => row.metadata.name, { id: "name", header: "Lista", cell: ({ row }) => <button type="button" className="table-action" disabled={busy} aria-pressed={selected?.list_id === row.original.list_id} onClick={() => void operate(async () => accept(await readList(token, tenant, row.original.list_id)))}>{row.original.metadata.name}</button> }),
    helper.accessor(row => purposes[row.metadata.purpose_code], { id: "purpose", header: "Propósito" }),
    helper.accessor("content_version", { header: "Versión", cell: ({ getValue }) => getValue() || "Sin contenido" }),
    helper.accessor("active_entries", { header: "Entradas activas" }),
    helper.accessor("review_due_on", { header: "Revisión vence", cell: ({ getValue }) => <>{getValue()}{getValue() < today() ? <> <Badge tone="warning">Vencida</Badge></> : null}</> }),
    helper.accessor("status", { header: "Estado", cell: ({ row }) => row.original.status === "retired" ? <Badge tone="neutral">Retirada</Badge> : row.original.metadata.retain_until < today() ? <Badge tone="danger">Retención vencida</Badge> : <Badge tone="success">Activa</Badge> }),
  ]), [busy, selected, token, tenant]);
  if (!canRead && !canManage) return <EmptyState title="Sin acceso a listas privadas" detail="Tu rol puede usar listas en verificaciones de casos, pero no consultar su contenido. Pide acceso a un administrador del espacio." />;
  return <div className="stack">
    <CoverageNotice>Las listas privadas son registros de tu organización con un propósito declarado. No se publican, no se comparten con otros espacios ni se usan fuera de las verificaciones de relación. Una coincidencia es un candidato que exige revisión humana; sin coincidencia no equivale a aprobación.</CoverageNotice>
    {pending ? <Panel title="Operación pendiente de comprobar"><p role="status">Una pérdida de conexión no demuestra que el cambio falló. Recupera el recibo con la misma clave antes de hacer otro cambio.</p><div className="action-row"><button type="button" className="button button-primary" disabled={busy} onClick={() => void operate(async () => { const result = await reconcileList(token, tenant, actor, () => mounted.current); accept(result.list); setMessage(`Recibo recuperado: revisión ${result.list.revision}${result.version ? `, versión ${result.version.version}` : ""}.`); })}>Recuperar recibo</button></div><p>La clave se conserva hasta verificar el recibo o comprobar que una solicitud rechazada no se guardó.</p></Panel> : null}
    {error ? <ErrorState error={error} /> : null}
    {stale && selected ? <button type="button" className="button button-secondary" disabled={busy} onClick={() => void operate(async () => accept(await readList(token, tenant, selected.list_id)))}>Volver a abrir la versión vigente</button> : null}
    {message ? <p className="work-message" role="status">{message}</p> : null}
    {canRead ? <Panel title="Listas privadas del espacio" subtitle="Ordenadas por identificador; el contenido no viaja en direcciones web.">
      {lists === null ? <LoadingState label="Consultando listas privadas…" /> : lists.length ? <Grid label="Listas privadas" data={lists} columns={columns} rowId={row => row.list_id} /> : <EmptyState title="Sin listas privadas" detail={canManage ? "Crea una lista con propósito, base legal y plazo de conservación explícitos." : "Un administrador aún no ha creado listas en este espacio."} />}
      {cursor ? <button type="button" className="button button-secondary" disabled={busy} onClick={() => void operate(async () => { const page = await listLists(token, tenant, cursor); setLists(prior => [...(prior ?? []), ...page.items]); setCursor(page.next_cursor); })}>Más listas</button> : null}
    </Panel> : null}
    {canManage ? <details className="panel" open={creating} onToggle={event => setCreating(event.currentTarget.open)}><summary>Crear una lista privada</summary><form onSubmit={(event: FormEvent) => { event.preventDefault(); void operate(async () => { const result = await run({ action: "create", body: { metadata: draft, reason } }); accept(result.list); setDraft(freshMetadata(actor)); setReason(""); setCreating(false); setMessage("Lista creada y verificada. Añade entradas o importa un archivo."); }); }}><fieldset className="work-form-grid" disabled={busy || Boolean(pending)}>
      <MetadataFields value={draft} onChange={setDraft} members={members} purposeLocked={false} />
      <Field label="Motivo de creación" wide><textarea required minLength={3} maxLength={1000} rows={2} value={reason} onChange={event => setReason(event.target.value)} /></Field>
      <button className="button button-primary" type="submit">Crear lista</button>
    </fieldset></form></details> : null}
    {selected ? <ListDetail key={selected.list_id} list={selected} token={token} tenant={tenant} canManage={canManage} members={members} busy={busy || Boolean(pending)} operate={operate} run={run} accept={accept} setMessage={setMessage} /> : null}
    {selected && canManage ? <PrivateListRetention key={`${selected.list_id}:${selected.revision}`} session={{ token, tenant, actor }} list={selected.list_id} /> : null}
  </div>;
}

type DetailProps = { list: PrivateList; token: string; tenant: string; canManage: boolean; members: string[]; busy: boolean; operate: (action: () => Promise<void>) => Promise<void>; run: (command: ListCommand) => ReturnType<typeof mutateList>; accept: (value: PrivateList) => void; setMessage: (value: string) => void };

function ListDetail(props: DetailProps) {
  const { list } = props;
  const expired = list.metadata.retain_until < today(), usable = list.status === "active" && !expired;
  return <Panel title={list.metadata.name} subtitle={`${purposes[list.metadata.purpose_code]} · revisión ${list.revision} · versión de contenido ${list.content_version || "sin contenido"}`}>
    <div className="action-row">{list.status === "retired" ? <Badge>Retirada</Badge> : expired ? <Badge tone="danger">Retención vencida: contenido retenido</Badge> : <Badge tone="success">Activa</Badge>}{list.review_due_on < today() ? <Badge tone="warning">Revisión del responsable vencida el {list.review_due_on}</Badge> : <Badge tone="info">Revisión vence el {list.review_due_on}</Badge>}<Badge>{list.active_entries} entradas activas</Badge></div>
    <Tabs defaultValue="summary"><TabsList className="work-tabs" aria-label="Secciones de la lista"><TabsTrigger value="summary">Resumen</TabsTrigger>{!expired ? <TabsTrigger value="entries">Entradas</TabsTrigger> : null}{props.canManage && usable ? <TabsTrigger value="import">Importar</TabsTrigger> : null}<TabsTrigger value="versions">Versiones</TabsTrigger><TabsTrigger value="cases">Casos afectados</TabsTrigger></TabsList>
      <TabsContent value="summary"><Summary {...props} usable={usable} /></TabsContent>
      {!expired ? <TabsContent value="entries"><Entries {...props} usable={usable} /></TabsContent> : null}
      {props.canManage && usable ? <TabsContent value="import"><Importer {...props} /></TabsContent> : null}
      <TabsContent value="versions"><Versions {...props} /></TabsContent>
      <TabsContent value="cases"><AffectedCases {...props} /></TabsContent>
    </Tabs>
  </Panel>;
}

function Summary({ list, token, tenant, canManage, members, busy, operate, run, accept, setMessage, usable }: DetailProps & { usable: boolean }) {
  const [metadata, setMetadata] = useState(list.metadata), [reason, setReason] = useState(""), [retire, setRetire] = useState(false);
  const [history, setHistory] = useState<PrivateList[]>([]), [before, setBefore] = useState<string | null>(null);
  const change = (action: "update" | "confirm_review" | "retire") => operate(async () => { const result = await run({ action: `change:${list.list_id}`, body: { expected_revision: list.revision, action, metadata: action === "update" ? metadata : null, reason } }); accept(result.list); setReason(""); setRetire(false); setMessage(action === "retire" ? "Lista retirada: deja de usarse en verificaciones y no admite cambios." : action === "confirm_review" ? "Revisión del responsable registrada." : "Datos de la lista actualizados."); });
  return <div className="stack">
    <dl className="work-form-grid"><div><dt>Base legal</dt><dd>{list.metadata.legal_basis}</dd></div><div><dt>Responsable</dt><dd>{list.metadata.owner_id}</dd></div><div><dt>Conservar hasta</dt><dd>{list.metadata.retain_until}</dd></div><div><dt>Última revisión confirmada</dt><dd>{new Date(list.reviewed_at).toLocaleString("es-CO")} · cada {list.metadata.review_cadence_days} días</dd></div><div><dt>Último cambio</dt><dd>{list.updated_by} · {new Date(list.updated_at).toLocaleString("es-CO")} · {list.reason}</dd></div><div><dt>Integridad</dt><dd><code className="private-list-hash">{list.sha256}</code></dd></div></dl>
    {canManage && list.status === "active" ? <form onSubmit={event => { event.preventDefault(); void change("update"); }}><fieldset className="work-form-grid" disabled={busy}>
      {usable ? <MetadataFields value={metadata} onChange={setMetadata} members={members} purposeLocked /> : <p className="work-wide">Terminó la retención: el contenido ya no se muestra ni se usa. Solo puede retirarse.</p>}
      <Field label="Motivo del cambio" wide><textarea required minLength={3} maxLength={1000} rows={2} value={reason} onChange={event => setReason(event.target.value)} /></Field>
      <div className="action-row work-wide">{usable ? <><button className="button button-primary" type="submit">Guardar datos</button><button className="button button-secondary" type="button" disabled={reason.trim().length < 3} onClick={() => void change("confirm_review")}>Confirmar revisión del contenido</button></> : null}<label className="work-check"><input type="checkbox" checked={retire} onChange={event => setRetire(event.target.checked)} />Entiendo que retirar es definitivo</label><button className="button button-secondary" type="button" disabled={!retire || reason.trim().length < 3} onClick={() => void change("retire")}>Retirar lista</button></div>
    </fieldset></form> : null}
    <button type="button" className="button button-secondary" disabled={busy} onClick={() => void operate(async () => { const page = await listHistory(token, tenant, list.list_id); setHistory(page.items); setBefore(page.next_cursor); })}>Consultar historial de la lista</button>
    {history.length ? <ol>{history.map(item => <li key={item.revision}>Revisión {item.revision} · {{ created: "Creada", updated: "Datos actualizados", reviewed: "Revisión confirmada", retired: "Retirada", content: `Contenido versión ${item.content_version}` }[item.change]} · {item.updated_by} · {new Date(item.updated_at).toLocaleString("es-CO")} · {item.reason}</li>)}</ol> : null}
    {before ? <button type="button" className="button button-secondary" disabled={busy} onClick={() => void operate(async () => { const page = await listHistory(token, tenant, list.list_id, before); setHistory(prior => [...prior, ...page.items]); setBefore(page.next_cursor); })}>Revisiones anteriores</button> : null}
  </div>;
}

function EntryForm({ initial, onSubmit, onCancel, busy }: { initial: EntryDraft; onSubmit: (draft: EntryDraft, reason: string) => void; onCancel: () => void; busy: boolean }) {
  const [draft, setDraft] = useState(initial), [aliases, setAliases] = useState(initial.aliases.join(" | ")), [reason, setReason] = useState("");
  const set = (key: keyof EntryDraft, value: string) => setDraft(prior => ({ ...prior, [key]: value }));
  return <form onSubmit={event => { event.preventDefault(); onSubmit({ ...draft, aliases: aliases.split("|").map(item => item.trim()).filter(Boolean) }, reason); }}><fieldset className="work-form-grid" disabled={busy}>
    <Field label="NIT de persona jurídica (opcional)"><input inputMode="numeric" maxLength={40} placeholder="900.123.456-7" value={draft.identifier} onChange={event => set("identifier", event.target.value)} /></Field>
    <Field label="Nombre o razón social"><input required maxLength={300} value={draft.primary_name} onChange={event => set("primary_name", event.target.value)} /></Field>
    <Field label="Alias, separados por |"><input maxLength={1000} value={aliases} onChange={event => setAliases(event.target.value)} /></Field>
    <Field label="Categoría"><input required maxLength={80} value={draft.category} onChange={event => set("category", event.target.value)} /></Field>
    <Field label="Vigente hasta (opcional)"><input type="date" min={today()} value={draft.valid_until} onChange={event => set("valid_until", event.target.value)} /></Field>
    <Field label="Referencia interna (opcional)"><input maxLength={200} value={draft.source_reference} onChange={event => set("source_reference", event.target.value)} /></Field>
    <Field label="Nota privada (no se copia a los casos)" wide><textarea maxLength={1000} rows={2} value={draft.private_note} onChange={event => set("private_note", event.target.value)} /></Field>
    <Field label="Motivo del cambio" wide><textarea required minLength={3} maxLength={1000} rows={2} value={reason} onChange={event => setReason(event.target.value)} /></Field>
    <div className="action-row work-wide"><button className="button button-primary" type="submit">Guardar como nueva versión</button><button className="button button-secondary" type="button" onClick={onCancel}>Descartar</button></div>
  </fieldset></form>;
}

function Entries({ list, token, tenant, canManage, busy, operate, run, accept, setMessage, usable }: DetailProps & { usable: boolean }) {
  const [query, setQuery] = useState(""), [items, setItems] = useState<ListEntry[] | null>(null), [cursor, setCursor] = useState<string | null>(null);
  const [editing, setEditing] = useState<ListEntry | "new" | null>(null), [removing, setRemoving] = useState<ListEntry | null>(null), [reason, setReason] = useState("");
  const [history, setHistory] = useState<ListEntry[]>([]);
  const [failure, setFailure] = useState<Error | null>(null);
  const search = (next = "") => operate(async () => { const page = await searchEntries(token, tenant, list.list_id, query, next); setItems(prior => next ? [...(prior ?? []), ...page.items] : page.items); setCursor(page.next_cursor); });
  // Initial reads have their own state so a concurrent command never leaves a stuck loader.
  useEffect(() => { let current = true; setItems(null); void searchEntries(token, tenant, list.list_id, "").then(page => { if (current) { setItems(page.items); setCursor(page.next_cursor); setFailure(null); } }).catch(error => { if (current) { setItems([]); setFailure(describe(error)); } }); return () => { current = false; }; }, [token, tenant, list.list_id, list.content_version]);
  const commit = (body: Extract<ListCommand, { action: `edit:${string}` }>["body"], text: string) => operate(async () => { const result = await run({ action: `edit:${list.list_id}`, body }); accept(result.list); setEditing(null); setRemoving(null); setReason(""); setMessage(text); });
  const helper = createColumnHelper<typeof features, ListEntry>();
  const columns = useMemo(() => helper.columns([
    helper.accessor(row => row.content!.primary_name, { id: "name", header: "Nombre" }),
    helper.accessor(row => row.content!.identifier, { id: "nit", header: "NIT", cell: ({ getValue }) => { const value = getValue(); return value ? `${value.value}-${value.check_digit}${value.check_digit_status === "calculated_not_declared" ? " (dígito calculado)" : ""}` : "Sin NIT"; } }),
    helper.accessor(row => row.content!.aliases.join(" · "), { id: "aliases", header: "Alias", cell: ({ getValue }) => getValue() || "—" }),
    helper.accessor(row => row.content!.category, { id: "category", header: "Categoría" }),
    helper.accessor(row => row.content!.valid_until, { id: "valid", header: "Vigente hasta", cell: ({ getValue }) => { const value = getValue(); return value ? <>{value}{value < today() ? <> <Badge tone="warning">Vencida</Badge></> : null}</> : "Sin fecha"; } }),
    helper.display({ id: "actions", header: "Acciones", cell: ({ row }) => canManage ? <div className="action-row"><button type="button" className="table-action" disabled={busy || !usable} onClick={() => { setEditing(row.original); setRemoving(null); }}>Editar</button><button type="button" className="table-action" disabled={busy || !usable} onClick={() => { setRemoving(row.original); setEditing(null); }}>Retirar</button><button type="button" className="table-action" disabled={busy} onClick={() => void operate(async () => setHistory(await entryHistory(token, tenant, list.list_id, row.original.entry_id)))}>Historial</button></div> : "Solo lectura" }),
  ]), [busy, canManage, usable, token, tenant, list.list_id]);
  return <div className="stack">
    <form className="case-search" onSubmit={event => { event.preventDefault(); void search(); }}><label>Buscar por nombre, alias o NIT (mínimo 3 dígitos)<input maxLength={120} value={query} onChange={event => setQuery(event.target.value)} /></label><button className="button button-secondary" disabled={busy}>Buscar</button></form>
    <p>La búsqueda viaja en el cuerpo de la solicitud privada; no queda en la dirección web, el historial del navegador ni los registros de acceso.</p>
    {failure ? <ErrorState error={failure} /> : null}
    {items === null ? <LoadingState label="Consultando entradas…" /> : items.length ? <Grid label={`Entradas de la versión ${list.content_version}`} data={items} columns={columns} rowId={row => row.entry_id} /> : <EmptyState title={list.content_version ? "Sin entradas para esta búsqueda" : "La lista no tiene contenido"} detail={list.content_version ? "Cambia el texto o limpia la búsqueda." : "Añade una entrada o importa un archivo CSV."} />}
    {cursor ? <button type="button" className="button button-secondary" disabled={busy} onClick={() => void search(cursor)}>Más entradas</button> : null}
    {canManage && usable && editing === null ? <button type="button" className="button button-secondary" disabled={busy} onClick={() => setEditing("new")}>Añadir entrada</button> : null}
    {editing ? <section aria-label="Editar entrada"><h3>{editing === "new" ? "Nueva entrada" : `Editar ${editing.content!.primary_name}`}</h3><EntryForm key={editing === "new" ? "new" : editing.entry_id} busy={busy} initial={editing === "new" ? emptyDraft() : { identifier: editing.content!.identifier ? `${editing.content!.identifier.value}-${editing.content!.identifier.check_digit}` : "", primary_name: editing.content!.primary_name, aliases: editing.content!.aliases, category: editing.content!.category, private_note: editing.content!.private_note, source_reference: editing.content!.source_reference, valid_until: editing.content!.valid_until ?? "" }} onCancel={() => setEditing(null)} onSubmit={(entry, why) => void commit({ expected_version: list.content_version, action: "upsert", entry_id: editing === "new" ? null : editing.entry_id, entry, reason: why }, "Entrada guardada en una nueva versión. Los casos que usaron la versión anterior deben volver a verificarse.")} /></section> : null}
    {removing ? <form onSubmit={event => { event.preventDefault(); void commit({ expected_version: list.content_version, action: "remove", entry_id: removing.entry_id, entry: null, reason }, "Entrada retirada en una nueva versión; las versiones anteriores conservan su historial."); }}><fieldset className="work-form-grid" disabled={busy}><p className="work-wide">Retirar «{removing.content!.primary_name}» crea una nueva versión. Deja de usarse en verificaciones nuevas; los casos anteriores conservan la evidencia de su versión.</p><Field label="Motivo del retiro" wide><textarea required minLength={3} maxLength={1000} rows={2} value={reason} onChange={event => setReason(event.target.value)} /></Field><div className="action-row work-wide"><button className="button button-primary" type="submit">Retirar entrada</button><button className="button button-secondary" type="button" onClick={() => setRemoving(null)}>Cancelar</button></div></fieldset></form> : null}
    {history.length ? <section aria-label="Historial de la entrada"><h3>Historial de la entrada</h3><ol>{history.map(item => <li key={item.revision}>Revisión {item.revision} · versión {item.list_version} · {item.status === "removed" ? `Retirada: ${item.removal_reason}` : item.content!.primary_name} · {item.updated_by} · {new Date(item.updated_at).toLocaleString("es-CO")}</li>)}</ol></section> : null}
  </div>;
}

function Importer({ list, token, busy, operate, run, accept, setMessage }: DetailProps) {
  const [text, setText] = useState(""), [fileName, setFileName] = useState(""), [delimiter, setDelimiter] = useState<"," | ";" | "\t">(",");
  const [hasHeader, setHasHeader] = useState(true), [mode, setMode] = useState<"append" | "replace">("append"), [category, setCategory] = useState("");
  const [preview, setPreview] = useState<ImportPreview | null>(null), [mapping, setMapping] = useState<ImportField[] | null>(null), [skip, setSkip] = useState(false), [reason, setReason] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const reset = () => { setPreview(null); setMapping(null); setSkip(false); };
  const body = (explicit: ImportField[] | null) => ({ expected_version: list.content_version, csv_text: text, delimiter, has_header: hasHeader, mapping: explicit, mode, default_category: category.trim() || null });
  const current = preview && mapping && !preview.mapping_proposed && preview.mapping.join() === mapping.join();
  const blockers = preview?.blockers.filter(code => !(code === "ERROR_ROWS_PRESENT" && skip && mode === "append")) ?? [];
  const helper = createColumnHelper<typeof features, ImportPreview["rows"][number]>();
  const columns = useMemo(() => helper.columns([
    helper.accessor("row", { header: "Fila" }),
    helper.accessor("action", { header: "Resultado", cell: ({ getValue }) => ({ new: <Badge tone="success">Nueva</Badge>, update: <Badge tone="info">Actualiza</Badge>, unchanged: <Badge>Sin cambios</Badge>, error: <Badge tone="danger">Error</Badge> })[getValue()] }),
    helper.accessor("primary_name", { header: "Nombre normalizado", cell: ({ getValue }) => getValue() ?? "—" }),
    helper.accessor("identifier", { header: "NIT normalizado", cell: ({ getValue }) => getValue() ?? "—" }),
    helper.accessor(row => [...row.errors, ...row.notes].map(code => codeLabels[code] ?? code).join(" · "), { id: "detail", header: "Errores y normalización", cell: ({ getValue }) => getValue() || "—" }),
  ]), []);
  return <div className="stack">
    <p>El archivo se lee en este navegador como texto UTF-8 y solo se envía para la vista previa y la confirmación; no se guarda en el navegador ni se conserva el archivo original, solo las entradas confirmadas y el recibo con su huella.</p>
    <div className="work-form-grid">
      <Field label="Archivo CSV (máximo 512 KiB y 5.000 filas)"><input ref={input} type="file" accept=".csv,text/csv" disabled={busy} onChange={event => { const file = event.target.files?.[0]; reset(); setText(""); setFileName(""); if (file) void operate(async () => { const read = await readCsvFile(file); setText(read.text); setDelimiter(read.delimiter); setFileName(file.name); }); }} /></Field>
      <Field label="Separador"><select value={delimiter} onChange={event => { setDelimiter(event.target.value as typeof delimiter); reset(); }}><option value=",">Coma (,)</option><option value=";">Punto y coma (;)</option><option value={"\t"}>Tabulador</option></select></Field>
      <label className="work-check"><input type="checkbox" checked={hasHeader} onChange={event => { setHasHeader(event.target.checked); reset(); }} />La primera fila tiene encabezados</label>
      <Field label="Modo"><select value={mode} onChange={event => { setMode(event.target.value as typeof mode); reset(); }}><option value="append">Añadir y actualizar; no retira entradas</option><option value="replace">Reemplazar: retira entradas ausentes del archivo</option></select></Field>
      <Field label="Categoría para filas sin categoría (opcional)"><input maxLength={80} value={category} onChange={event => { setCategory(event.target.value); reset(); }} /></Field>
    </div>
    {text ? <p role="status">Archivo cargado: {fileName} · {new Blob([text]).size.toLocaleString("es-CO")} bytes.</p> : null}
    <div className="action-row"><button type="button" className="button button-secondary" disabled={busy || !text} onClick={() => void operate(async () => { const result = await previewImport(token, list.list_id, body(null)); setPreview(result); setMapping(result.mapping); })}>Ver columnas y vista previa</button>{text ? <button type="button" className="button button-secondary" disabled={busy} onClick={() => { setText(""); setFileName(""); reset(); if (input.current) input.current.value = ""; }}>Descartar archivo</button> : null}</div>
    {preview && mapping ? <section className="stack" aria-label="Vista previa de importación">
      <h3>Asignación de columnas</h3>
      <div className="work-form-grid">{preview.columns.map(column => <Field key={column.index} label={`${column.header}${column.samples.length ? ` (ej.: ${column.samples.join(" · ")})` : ""}`}><select value={mapping[column.index]} onChange={event => setMapping(prior => prior!.map((value, index) => index === column.index ? event.target.value as ImportField : value))}>{Object.entries(importFields).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></Field>)}</div>
      {!current ? <button type="button" className="button button-primary" disabled={busy} onClick={() => void operate(async () => { const result = await previewImport(token, list.list_id, body(mapping)); setPreview(result); setMapping(result.mapping); })}>Confirmar asignación y actualizar vista previa</button> : null}
      <p>Base: versión {preview.base_version} · {preview.rows_total} filas · {preview.counts.new} nuevas · {preview.counts.update} actualizadas · {preview.counts.unchanged} sin cambios · {preview.counts.error} con errores · {preview.counts.remove} a retirar · {preview.counts.notes} con normalizaciones · resultado {preview.resulting_active_entries} entradas activas.</p>
      {preview.rows.length ? <Grid label="Filas de la vista previa" data={preview.rows} columns={columns} rowId={row => String(row.row)} /> : null}
      {preview.rows_truncated ? <p role="status">Vista parcial: se muestran todas las filas con errores o normalizaciones (hasta 200) y las primeras restantes, de {preview.rows_total}.</p> : null}
      {preview.removals.length ? <details open><summary>Entradas que se retirarán ({preview.counts.remove})</summary><ul>{preview.removals.map(item => <li key={item.entry_id}>{item.primary_name}{item.identifier ? ` · ${item.identifier}` : ""}</li>)}</ul>{preview.removals_truncated ? <p>Se muestran 200.</p> : null}</details> : null}
      {blockers.length ? <ul aria-label="Bloqueos">{blockers.map(code => <li key={code}>{codeLabels[code] ?? code}</li>)}</ul> : null}
      {current && mode === "append" && preview.counts.error ? <label className="work-check"><input type="checkbox" checked={skip} onChange={event => setSkip(event.target.checked)} />Omitir las {preview.counts.error} filas con errores; quedan registradas por número de fila en el recibo</label> : null}
      {current ? <form onSubmit={event => { event.preventDefault(); void operate(async () => { const result = await run({ action: `import:${list.list_id}`, body: { ...body(mapping), mapping, skip_invalid_rows: skip && mode === "append", preview_sha256: preview.preview_sha256, reason } }); accept(result.list); setText(""); setFileName(""); reset(); setReason(""); if (input.current) input.current.value = ""; setMessage(`Importación confirmada como versión ${result.version?.version}: ${result.version?.added} nuevas, ${result.version?.updated} actualizadas, ${result.version?.removed} retiradas.`); }); }}><fieldset className="work-form-grid" disabled={busy || blockers.length > 0}><Field label="Motivo de la importación" wide><textarea required minLength={3} maxLength={1000} rows={2} value={reason} onChange={event => setReason(event.target.value)} /></Field><button className="button button-primary" type="submit">Confirmar exactamente esta vista previa</button></fieldset></form> : <p>Confirma la asignación para habilitar la importación.</p>}
    </section> : null}
  </div>;
}

function Versions({ list, token, tenant, canManage, busy, operate, setMessage }: DetailProps) {
  const [items, setItems] = useState<ListVersion[] | null>(null), [before, setBefore] = useState<string | null>(null);
  const [failure, setFailure] = useState<Error | null>(null);
  useEffect(() => { let current = true; setItems(null); void listVersions(token, tenant, list.list_id).then(page => { if (current) { setItems(page.items); setBefore(page.next_cursor); setFailure(null); } }).catch(error => { if (current) { setItems([]); setFailure(describe(error)); } }); return () => { current = false; }; }, [token, tenant, list.list_id, list.content_version]);
  const expired = list.metadata.retain_until < today();
  const helper = createColumnHelper<typeof features, ListVersion>();
  const columns = useMemo(() => helper.columns([
    helper.accessor("version", { header: "Versión" }),
    helper.accessor("source", { header: "Origen", cell: ({ row }) => row.original.source === "import" ? `Importación (${row.original.import_receipt!.mode === "replace" ? "reemplazo" : "adición"})` : "Edición" }),
    helper.accessor(row => `${row.added} / ${row.updated} / ${row.removed}`, { id: "changes", header: "Nuevas / act. / retiradas" }),
    helper.accessor("active_entries", { header: "Activas" }),
    helper.accessor("created_at", { header: "Fecha", cell: ({ getValue }) => new Date(getValue()).toLocaleString("es-CO") }),
    helper.accessor("created_by", { header: "Autor" }),
    helper.accessor("reason", { header: "Motivo" }),
    helper.display({ id: "export", header: "Exportar", cell: ({ row }) => canManage && !expired ? <button type="button" className="table-action" disabled={busy} onClick={() => void operate(async () => { const file = await exportVersion(token, list.list_id, row.original.version); setMessage(`Exportación registrada: ${file.rows} filas; ${file.neutralized_cells} celdas neutralizadas contra fórmulas. Una copia descargada no puede recuperarse.`); })}>CSV</button> : "—" }),
  ]), [busy, canManage, expired, token, list.list_id]);
  return <div className="stack">
    <p>Cada versión es inmutable. Una verificación de caso queda ligada a la versión consultada; una versión nueva exige volver a verificar.</p>
    {failure ? <ErrorState error={failure} /> : null}
    {items === null ? <LoadingState label="Consultando versiones…" /> : items.length ? <Grid label="Versiones de contenido" data={items} columns={columns} rowId={row => String(row.version)} /> : <EmptyState title="Sin versiones" detail="La primera entrada o importación crea la versión 1." />}
    {items?.filter(item => item.import_receipt?.skipped_total).map(item => <details key={item.version}><summary>Versión {item.version}: {item.import_receipt!.skipped_total} filas omitidas</summary><p>Archivo <code className="private-list-hash">{item.import_receipt!.file_sha256}</code> · filas {item.import_receipt!.skipped.map(row => row.row).join(", ")}</p></details>)}
    {before ? <button type="button" className="button button-secondary" disabled={busy} onClick={() => void operate(async () => { const page = await listVersions(token, tenant, list.list_id, before); setItems(prior => [...(prior ?? []), ...page.items]); setBefore(page.next_cursor); })}>Versiones anteriores</button> : null}
  </div>;
}

function AffectedCases({ list, token, busy, operate }: DetailProps) {
  const [page, setPage] = useState<{ items: Affected[]; next: string | null } | null>(null);
  const [failure, setFailure] = useState<Error | null>(null);
  const more = (cursor: string) => operate(async () => { const result = await affectedCases(token, list.list_id, cursor); setPage(prior => ({ items: [...(prior?.items ?? []), ...result.items], next: result.next_cursor })); });
  useEffect(() => { let current = true; setPage(null); void affectedCases(token, list.list_id).then(result => { if (current) { setPage({ items: result.items, next: result.next_cursor }); setFailure(null); } }).catch(error => { if (current) { setPage({ items: [], next: null }); setFailure(describe(error)); } }); return () => { current = false; }; }, [token, list.list_id, list.revision]);
  const helper = createColumnHelper<typeof features, Affected>();
  const columns = useMemo(() => helper.columns([
    helper.accessor("title", { header: "Caso", cell: ({ row }) => <Link to="/cases" search={{ case: row.original.case_id }}>{row.original.title}</Link> }),
    helper.accessor("case_revision", { header: "Revisión" }),
    helper.accessor("used_version", { header: "Versión usada" }),
    helper.accessor("state", { header: "Estado", cell: ({ getValue }) => stateLabels[getValue()] }),
    helper.accessor("required", { header: "Obligatoria", cell: ({ getValue }) => getValue() ? "Sí" : "No" }),
  ]), []);
  return <div className="stack">
    <p>Casos cuya revisión vigente usó una versión anterior, una entrada vencida o esta lista retirada o vencida. No pueden aprobarse hasta volver a verificar la lista desde el caso; su evidencia histórica no cambia.</p>
    {failure ? <ErrorState error={failure} /> : null}
    {page === null ? <LoadingState label="Buscando casos afectados…" /> : page.items.length ? <Grid label="Casos afectados" data={page.items} columns={columns} rowId={row => `${row.case_id}:${row.check_id}`} /> : failure ? null : <EmptyState title="Sin casos afectados visibles" detail="Ningún caso vigente que puedas ver depende de una versión anterior de esta lista." />}
    {page?.next ? <button type="button" className="button button-secondary" disabled={busy} onClick={() => void more(page.next!)}>Más casos</button> : null}
  </div>;
}
