import { getRouteApi } from "@tanstack/react-router";
import { MeaningReviewWorkspace } from "../components/MeaningReviewWorkspace";
import { PageIntro } from "../components/ui";

const route = getRouteApi("/meaning-review");
export function MeaningReviewScreen() {
  const { mapping } = route.useSearch();
  return <><PageIntro eyebrow="Administración de la plataforma" title="Revisión de significado" description="Unidades, granularidad, universo, correspondencias y particiones de cada contrato, con decisiones versionadas y su impacto antes de registrarlas." /><MeaningReviewWorkspace mapping={mapping} /></>;
}
