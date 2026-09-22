import { PrivateWorkspaceAccess, usePrivateWorkspace } from "../components/PrivateWorkspace";
import { MembershipSettings } from "../components/MembershipSettings";
import { PageIntro } from "../components/ui";

export function TeamScreen() {
  const { session } = usePrivateWorkspace();
  const canManage = session?.principal.permissions.includes("membership:manage");
  return <><PageIntro eyebrow="Espacio privado" title="Equipo y acceso" description="Invita miembros, asigna permisos y revoca acceso a tu organización." /><PrivateWorkspaceAccess />
    {session ? canManage && !session.token ? <MembershipSettings key={session.principal.principal_id} /> : <p>La administración del equipo requiere una sesión de administrador del espacio.</p> : null}
  </>;
}
