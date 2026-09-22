import { PrivateWorkspaceAccess, usePrivateWorkspace } from "../components/PrivateWorkspace";
import { ServiceAccountsWorkspace } from "../components/ServiceAccountsWorkspace";
import { WebhookWorkspace } from "../components/WebhookWorkspace";
import { PageIntro } from "../components/ui";
export function IntegrationsScreen() {
  const { session } = usePrivateWorkspace();
  return <><PageIntro eyebrow="Administración del espacio" title="Integraciones y API" description="Emite credenciales con permisos explícitos y administra notificaciones firmadas a receptores aprobados." /><PrivateWorkspaceAccess />{session ? <div className="stack"><ServiceAccountsWorkspace /><WebhookWorkspace /></div> : null}</>;
}
