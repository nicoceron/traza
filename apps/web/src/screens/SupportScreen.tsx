import { SupportWorkspace } from "../components/SupportWorkspace";
import { PageIntro } from "../components/ui";
import { usePrivateWorkspace } from "../components/PrivateWorkspace";
import { SupportContact } from "./LegalScreen";

export function SupportScreen() {
  const { session } = usePrivateWorkspace();
  return <>
    <PageIntro eyebrow="Ayuda" title="Soporte y estado" description="Escríbenos si necesitas ayuda con una consulta, tu organización o un pago." />
    <SupportContact />
    {session ? <SupportWorkspace /> : null}
  </>;
}
