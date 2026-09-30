import { CounterpartyPortal } from "../components/CounterpartyPortal";
import { PageIntro } from "../components/ui";

export function CounterpartyPortalScreen() {
  return <><PageIntro eyebrow="Solicitud privada" title="Completar solicitud de información" description="Este enlace solo permite ver y completar esta solicitud. No da acceso a otros datos de la organización que la envió." /><CounterpartyPortal /></>;
}
