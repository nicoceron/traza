import type { GeoLayer } from "../geo-analytics";

const sourceDates = {
  census: { title: "Censo observado en 2018 · histórico", note: "Los habitantes, hogares y viviendas de estas manzanas corresponden a 2018. La fecha de consulta no actualiza la población. Hay proyecciones más recientes para municipios y otras áreas; requieren un análisis separado.", url: "https://geoportal.dane.gov.co/geovisores/sociedad/cnpv-2018/", link: "Fuente del censo" },
  buildings: { title: "Construcciones · contenido fechado 30 nov 2025", note: "IDECA reporta esa fecha para el contenido y enlaza el servicio catastral utilizado aquí. La fecha del portal y la fecha de consulta son diferentes de la vigencia del dato.", url: "https://www.ideca.gov.co/recursos/mapas/construccion", link: "Fecha publicada por IDECA" },
  crashes: { title: "Palmira · registros de 2024", note: "Este mapa conserva el periodo de la fuente conectada. Consulta también las publicaciones viales de Bogotá de 2025 y 2026 en Pendientes de revisión, con acceso al anuario, su Excel y la infografía semestral.", url: "https://www.datos.gov.co/d/sjpx-eqfp", link: "Fuente de los registros" },
} as const;

export function GeoSourceFreshness({ layer, onReview }: { layer: GeoLayer; onReview: () => void }) {
  const source = sourceDates[layer];
  return <aside className="geo-freshness" aria-label="Vigencia de los datos"><div><strong>{source.title}</strong><p>{source.note}</p></div><div className="geo-freshness-actions"><a href={source.url} target="_blank" rel="noreferrer">{source.link}</a><button onClick={onReview}>{layer === "crashes" ? "Ver publicaciones viales 2025–2026" : "Ver fuentes más recientes"}</button></div></aside>;
}

const roadPublications = [
  {
    title: "Anuario de Siniestralidad Vial de Bogotá 2025",
    period: "Enero–diciembre de 2025 · Bogotá",
    detail: "Publicación oficial con indicadores de seguridad vial y un archivo Excel de datos disponible para descargar.",
    review: "Integración geográfica pendiente: falta revisar el contenido del Excel y verificar qué registros o áreas pueden representarse en el mapa.",
    links: [
      { label: "Abrir anuario PDF", url: "https://observatorio.movilidadbogota.gov.co/sites/default/files/2026-06/ANUARIO%20SINIESTRALIDAD%202025.pdf" },
      { label: "Descargar datos Excel", url: "https://observatorio.movilidadbogota.gov.co/sites/default/files/2026-07/Base_Anuario_de_Siniestralidad_Vial_2025%20%282%29.xlsx" },
      { label: "Página oficial · 2025", url: "https://observatorio.movilidadbogota.gov.co/publicaciones/anuarios" },
    ],
  },
  {
    title: "Siniestralidad vial · primer semestre de 2026",
    period: "Enero–junio de 2026 · Bogotá",
    detail: "Infografía oficial sobre siniestros viales graves durante el primer semestre de 2026.",
    review: "Integración geográfica pendiente: esta publicación presenta indicadores agregados; aún no se han verificado registros de eventos con coordenadas para esta edición.",
    links: [
      { label: "Ver infografía 2026", url: "https://observatorio.movilidadbogota.gov.co/sites/default/files/2026-08/omb-Infografia-siniestros-graves-1er-semestre-2026.webp" },
      { label: "Página oficial · 2026", url: "https://observatorio.movilidadbogota.gov.co/publicaciones/infografias/2026-sem-i-siniestralidad-vial" },
    ],
  },
];

export function GeoRoadPublications() {
  return <section className="geo-newer-sources geo-road-publications" aria-labelledby="geo-road-publications-title">
    <h2 id="geo-road-publications-title">Publicaciones viales de Bogotá · 2025–2026</h2>
    <p>Observatorio de Movilidad de Bogotá · Secretaría Distrital de Movilidad. Publicaciones disponibles para consulta; su incorporación al mapa está pendiente de revisión. El mapa conectado sigue mostrando Palmira 2024.</p>
    <div>{roadPublications.map(publication => <article key={publication.title}>
      <span>Pendiente de revisión geográfica</span>
      <h3>{publication.title}</h3>
      <strong>{publication.period}</strong>
      <p>{publication.detail}</p>
      <nav className="geo-publication-links" aria-label={`Archivos de ${publication.title}`}>{publication.links.map(link => <a key={link.url} href={link.url} target="_blank" rel="noreferrer">{link.label} ↗</a>)}</nav>
      <p className="geo-publication-review">{publication.review}</p>
    </article>)}</div>
    <p>Enlaces oficiales verificados el 23 sep 2026. Estas referencias no se suman al conteo del inventario original.</p>
  </section>;
}

const newerSources = [
  { title: "Población municipal · proyecciones 2026", period: "Edición DANE · 8 ago 2025", detail: "Series 2018–2042 por municipio, área, sexo y edad. Incluyen 2026; son estimaciones basadas en el CNPV 2018, no nuevos conteos por manzana.", url: "https://www.dane.gov.co/index.php/estadisticas-por-tema/demografia-y-poblacion/proyecciones-de-poblacion" },
  { title: "Población de Bogotá · localidades y UPZ", period: "Catálogo SDP · 14 may 2025", detail: "Tablas oficiales de proyecciones territoriales. Pendiente verificar el periodo de cada archivo y la correspondencia con sus polígonos antes de sumarlas en un mapa.", url: "https://datosabiertos.bogota.gov.co/dataset/proyecciones-y-retroproyecciones-de-poblacion-2005-2035" },
  { title: "Marco Geoestadístico Nacional 2025", period: "Cartografía DANE · 2025", detail: "Manzanas y divisiones geográficas más recientes. La capa de manzanas contiene geometría y códigos, no población actualizada.", url: "https://geoportal.dane.gov.co/mparcgis/rest/services/MGN2025/Serv_CapasMGN_2025/MapServer/215" },
];

export function GeoNewerSources() {
  return <section className="geo-newer-sources" aria-label="Fuentes más recientes por incorporar"><h2>Fuentes más recientes por incorporar</h2><p>Referencias verificadas el 23 sep 2026. Pendientes de integración y revisión del contenido; no se suman al conteo del inventario original.</p><div>{newerSources.map(source => <article key={source.url}><span>Pendiente de revisión</span><h3>{source.title}</h3><strong>{source.period}</strong><p>{source.detail}</p><a href={source.url} target="_blank" rel="noreferrer">Consultar publicación oficial ↗</a></article>)}</div></section>;
}
