import { SupportWorkspace } from "../components/SupportWorkspace";
import { PageIntro } from "../components/ui";

export function SupportScreen() {
  return <><PageIntro eyebrow="Ayuda" title="Soporte y estado" description="Estado del servicio para clientes, operaciones fallidas con su traza y solicitudes de soporte ligadas a una traza o a un caso." /><SupportWorkspace /></>;
}
