import type { ReactNode } from "react";
import { describeOperationsError } from "../operations-client";
import { Panel } from "./ui";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "./PrivateWorkspace";

/** Spanish explanation first; the code and trace are kept for a support request. */
export function OperationsError({ error }: { error: unknown }) {
  const { message, code, traceId } = describeOperationsError(error);
  return <div className="work-message work-error" role="alert"><p>{message}</p><p className="ops-trace">Código técnico: <code>{code}</code>{traceId ? <> · Traza: <code>{traceId}</code></> : null}</p></div>;
}

export function permitted(permissions: readonly string[], permission: string) { return permissions.includes("*") || permissions.includes(permission); }

/** Private workspace gate with an explicit, non-silent denial for missing roles. */
export function OperationsAccess({ permission, title, denial, children }: { permission: string; title: string; denial: string; children: (session: { token: string; tenant: string; actor: string; permissions: readonly string[] }) => ReactNode }) {
  const { session } = usePrivateWorkspace();
  if (!session) return <PrivateWorkspaceAccess />;
  const principal = session.principal;
  return <div className="stack"><PrivateWorkspaceAccess />{permitted(principal.permissions, permission) ? children({ token: session.token, tenant: principal.tenant_id ?? "", actor: principal.principal_id, permissions: principal.permissions }) : <Panel title={title}><p>{denial}</p></Panel>}</div>;
}

export function formatDate(value: string | null | undefined) { return value ? new Date(value).toLocaleString("es-CO", { dateStyle: "medium", timeStyle: "short" }) : "Sin fecha"; }
export function formatInteger(value: number | null | undefined) { return value === null || value === undefined ? "Sin dato" : new Intl.NumberFormat("es-CO").format(value); }
