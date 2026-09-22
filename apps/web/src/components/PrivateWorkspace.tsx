import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { principalSchema, privateCaseRequest } from "../private-cases";
import type { z } from "zod";
import { Panel } from "./ui";
import { CustomerAccess } from "./CustomerAccess";
import { clearCustomerSession, customerSession, signOutCustomer } from "../customer-auth";

type Session = { token: string; principal: z.infer<typeof principalSchema> };
const Context = createContext<{ session: Session | null; connect: (token: string) => Promise<void>; disconnect: () => Promise<void> } | null>(null);
export function PrivateWorkspaceProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null>(null);
  const epoch = useRef(0);
  useEffect(() => {
    const attempt = ++epoch.current;
    void customerSession().then(value => {
      if (attempt === epoch.current && value) setSession({ token: "", principal: value.principal });
    }).catch(() => {});
    return () => { epoch.current += 1; };
  }, []);
  const connect = async (token: string) => {
    const attempt = ++epoch.current;
    const principal = principalSchema.parse(await privateCaseRequest(token, "/v1/me"));
    if (!principal.active || !principal.tenant_id) throw new Error("TENANT_REQUIRED");
    if (attempt === epoch.current) setSession({ token, principal });
  };
  const disconnect = async () => {
    if (session && !session.token) await signOutCustomer();
    epoch.current += 1; clearCustomerSession(); setSession(null);
  };
  return <Context.Provider value={{ session, connect, disconnect }}>{children}</Context.Provider>;
}
export function usePrivateWorkspace() { const context = useContext(Context); if (!context) throw new Error("PRIVATE_PROVIDER_REQUIRED"); return context; }
export function PrivateWorkspaceAccess() {
  const { session, connect, disconnect } = usePrivateWorkspace();
  const [credential, setCredential] = useState(""); const [error, setError] = useState(""); const [busy, setBusy] = useState(false);
  return <Panel title="Espacio privado">
    {session ? <div className="action-row"><p>{session.principal.tenant_id} · {session.principal.principal_id}</p><button className="button button-secondary" disabled={busy} onClick={() => { setBusy(true); void disconnect().catch(() => setError("No se pudo confirmar el cierre de sesión. Vuelve a intentarlo.")).finally(() => setBusy(false)); }}>Cerrar acceso privado</button></div> : <><CustomerAccess /><details><summary>Acceso de operador</summary><form className="case-search" onSubmit={event => { event.preventDefault(); setBusy(true); setError(""); void connect(credential.trim()).then(() => setCredential("")).catch(() => setError("No se pudo verificar el acceso a este espacio.")).finally(() => setBusy(false)); }}>
      <label>Credencial privada del operador<input type="password" value={credential} autoComplete="off" onChange={event => setCredential(event.target.value)} required /></label><button className="button button-primary" disabled={busy}>Conectar</button>
      <p>El acceso se conserva en memoria durante la navegación. Los datos privados se guardan en el caso al pulsar Guardar.</p>
    </form></details></>}{error ? <p role="alert">{error}</p> : null}
  </Panel>;
}
