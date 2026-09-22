import { useEffect, useState } from "react";
import { Link } from "@tanstack/react-router";
import { usePrivateWorkspace } from "./PrivateWorkspace";
import { Panel } from "./ui";
import { privateCaseRequest } from "../private-cases";
import { kindLabels, labels, pageSchema, type WorkSummary } from "../workflows";

export function RecentWork() {
  const { session } = usePrivateWorkspace();
  const [rows, setRows] = useState<WorkSummary[]>([]);
  const [error, setError] = useState(false);
  const [loading, setLoading] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let current = true;
    setRows([]); setError(false);
    if (!session) return;
    setLoading(true);
    void privateCaseRequest(session.token, "/v1/workflows?limit=10").then(payload => {
      if (current) setRows(pageSchema.parse(payload).items);
    }).catch(() => { if (current) setError(true); }).finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [session, attempt]);
  if (!session) return <Panel title="Tu trabajo privado"><p><Link to="/cases">Inicia sesión para continuar casos guardados.</Link></p></Panel>;
  const reviewer = session.principal.permissions.includes("case:review");
  return <Panel title="Trabajo reciente" subtitle="Hasta diez casos actualizados en tu organización. Abre la biblioteca para buscar y consultar otras páginas.">
    {loading ? <p role="status">Cargando casos…</p> : error ? <p role="alert">No fue posible cargar los casos. <button className="button button-secondary" onClick={() => setAttempt(value => value + 1)}>Reintentar</button></p> : rows.length ? <ul className="principle-list">{rows.map(row => <li key={row.case_id}><Link to="/cases" search={{ case: row.case_id }}>{row.title}</Link> · {kindLabels[row.kind]} · {labels[row.status] ?? row.status}{row.owner === session.principal.principal_id ? " · A tu cargo" : ""}{reviewer && row.status === "pending" ? " · Pendiente de revisión" : ""}</li>)}</ul> : <p>No hay casos guardados en este espacio.</p>}
    <Link to="/cases">Abrir biblioteca de casos</Link>
  </Panel>;
}
