import { z } from "zod";

// Closed serving bindings, checked against P01 by the client contract tests.
export const capabilityIds = ["organization_lookup", "organization_screening", "company_directory", "buyer_discovery", "decision_reads", "survey_reads", "dane_profiles", "geo:bogota-population-upz-2026", "geo:bogota-census-2018", "geo:bogota-buildings", "geo:bogota-crashes", "geo:bogota-land-value-2026", "geo:bogota-land-use-2026", "geo:bogota-stratification", "geo:bogota-hazard-flood", "geo:bogota-hazard-ponding", "geo:bogota-hazard-landslide", "geo:bogota-hazard-torrential", "geo:bogota-facilities-2025", "geo:medellin-census-2018", "geo:cali-census-2018", "geo:barranquilla-census-2018", "geo:bucaramanga-census-2018"] as const;
export const capabilitySchema = z.enum(capabilityIds);

export const capabilityLabels: Record<string, string> = {
  "organization_lookup": "Consulta de sociedades por NIT o nombre",
  "organization_screening": "Verificación en listas OFAC y revisión manual de la ONU",
  "company_directory": "Directorio de empresas (Supersociedades y RUES)",
  "buyer_discovery": "Compradores públicos en SECOP II",
  "decision_reads": "Recetas territoriales de decisión",
  "dane_profiles": "Perfiles económicos retenidos del DANE",
  "survey_reads": "Encuestas y estimaciones publicadas del DANE",
  "geo:bogota-population-upz-2026": "Bogotá · Población proyectada por UPZ, 2026",
  "geo:bogota-census-2018": "Bogotá · Censo de población y vivienda, 2018",
  "geo:bogota-buildings": "Bogotá · Construcciones catastrales",
  "geo:bogota-crashes": "Bogotá · Siniestros viales SIMUR",
  "geo:bogota-land-value-2026": "Bogotá · Valor de referencia del suelo, 2026",
  "geo:bogota-land-use-2026": "Bogotá · Uso económico del suelo, 2026",
  "geo:bogota-stratification": "Bogotá · Estratificación socioeconómica",
  "geo:bogota-hazard-flood": "Bogotá · Amenaza por inundación",
  "geo:bogota-hazard-ponding": "Bogotá · Amenaza por encharcamiento",
  "geo:bogota-hazard-landslide": "Bogotá · Amenaza por movimientos en masa",
  "geo:bogota-hazard-torrential": "Bogotá · Amenaza por avenidas torrenciales",
  "geo:bogota-facilities-2025": "Bogotá · Equipamientos, 2025",
  "geo:medellin-census-2018": "Medellín · Censo de población y vivienda, 2018",
  "geo:cali-census-2018": "Cali · Censo de población y vivienda, 2018",
  "geo:barranquilla-census-2018": "Barranquilla · Censo de población y vivienda, 2018",
  "geo:bucaramanga-census-2018": "Bucaramanga · Censo de población y vivienda, 2018"
};
