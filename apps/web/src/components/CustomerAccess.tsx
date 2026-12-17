import { Link } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { customerLoginEnabled, startCustomerLogin } from "../customer-auth";

/** Login uses a provider redirect. No customer ever handles an API bearer. */
export function CustomerAccess() {
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [invite, setInvite] = useState("");
  const [tenant, setTenant] = useState("");
  useEffect(() => {
    let current = true;
    const fragment = new URLSearchParams(window.location.hash.slice(1));
    if (fragment.has("invite")) {
      setInvite(fragment.get("invite") ?? "");
      window.history.replaceState(null, "", window.location.pathname + window.location.search);
    }
    if (new URLSearchParams(window.location.search).get("login") === "failed") setError("No se pudo iniciar sesión. Comprueba la cuenta y la invitación e inténtalo de nuevo.");
    void customerLoginEnabled().then(value => { if (current) setEnabled(value); }).catch(() => { if (current) setError("No se pudo consultar el acceso. Vuelve a cargar la página."); });
    return () => { current = false; };
  }, []);
  return <section aria-label="Acceso de clientes">
    <h3>Accede a tu organización</h3>
    {enabled === false ? <p>El acceso de clientes aún no está habilitado. Contacta al administrador de tu organización.</p> : enabled ? <form className="case-search" onSubmit={event => {
      event.preventDefault(); setBusy(true); setError("");
      void startCustomerLogin({ inviteToken: invite, tenantId: tenant }).catch(() => { setError("No se pudo abrir el proveedor de acceso. Inténtalo de nuevo."); setBusy(false); });
    }}>
      <label>Organización (si perteneces a varias)<input value={tenant} onChange={event => setTenant(event.target.value)} autoComplete="organization" maxLength={128} /></label>
      <details open={Boolean(invite)}><summary>Tengo una invitación</summary><label>Código de invitación<input type="password" value={invite} onChange={event => setInvite(event.target.value)} autoComplete="off" maxLength={128} /></label></details>
      <button className="button button-primary" disabled={busy}>Continuar con mi cuenta</button>
      {!invite ? <Link to="/suscripcion">Crear una organización</Link> : null}
    </form> : !error ? <p role="status">Comprobando acceso…</p> : null}
    {error ? <p role="alert">{error}</p> : null}
  </section>;
}
