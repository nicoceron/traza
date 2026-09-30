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
    <p>Observatorio de Movilidad de Bogotá · Secretaría Distrital de Movilidad. Publicaciones con indicadores agregados. El mapa ya usa los siniestros georreferenciados de SIMUR, actualizados a diario; estas publicaciones sirven para contrastar cifras oficiales.</p>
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
  { title: "Población por localidad, UPZ y UPL · proyecciones 2005–2035", period: "SDP · publicado 14 may 2025 · incluye 2026", detail: "La cifra oficial más reciente para Bogotá por territorio. Pendiente: leer los archivos ODS y unirlos a los 20 polígonos de localidad, 112 de UPZ y 33 de UPL de Catastro.", url: "https://datosabiertos.bogota.gov.co/dataset/proyecciones-y-retroproyecciones-de-poblacion-2005-2035" },
  { title: "Proyecciones municipales DANE 2018–2042", period: "Edición DANE · 8 ago 2025", detail: "Población 2026 por municipio, área, sexo y edad. Son estimaciones basadas en el CNPV 2018, no nuevos conteos por manzana.", url: "https://www.dane.gov.co/index.php/estadisticas-por-tema/demografia-y-poblacion/proyecciones-de-poblacion" },
  { title: "Marco Geoestadístico Nacional 2025 · manzanas", period: "DANE · edición 2025 · 44.374 manzanas en Bogotá", detail: "Geometría y códigos más recientes, sin población. Pendiente: verificar la correspondencia completa con los códigos de 2018.", url: "https://geoportal.dane.gov.co/mparcgis/rest/services/MGN2025/Serv_CapasMGN_2025/MapServer/215" },
  { title: "Siniestros viales de Medellín", period: "Alcaldía de Medellín · 2019–2025 · 235.820 registros", detail: "Puntos con fecha y gravedad. Pendiente: confirmar condiciones de uso (el servicio no declara licencia) y revisar el significado de cada campo.", url: "https://www.medellin.gov.co/servidormapas/rest/services/transporte/VM_Accidentes/MapServer/0" },
  { title: "Estaciones de TransMilenio y paraderos SITP", period: "TRANSMILENIO · editado 29 sep 2026 · 152 estaciones, 7.358 paraderos", detail: "Útiles para análisis de acceso. Pendiente: confirmar licencia; el servicio no la declara.", url: "https://gis.transmilenio.gov.co/arcgis/rest/services/Troncal/consulta_estaciones_troncales/FeatureServer/0" },
  { title: "Cambio del área construida por manzana 2017–2026", period: "Catastro Bogotá · 10 periodos anuales", detail: "Permite comparar la transformación urbana año a año. Pendiente: definir la comparación por periodo y su presentación.", url: "https://serviciosgis.catastrobogota.gov.co/arcgis/rest/services/catastro/variacionareaconstruida/MapServer/1" },
];

export function GeoNewerSources() {
  return <section className="geo-newer-sources" aria-label="Fuentes más recientes por incorporar"><h2>Fuentes más recientes por incorporar</h2><p>Referencias verificadas el 30 sep 2026. Pendientes de integración y revisión; no se suman al conteo del inventario original.</p><div>{newerSources.map(source => <article key={source.url}><span>Pendiente de revisión</span><h3>{source.title}</h3><strong>{source.period}</strong><p>{source.detail}</p><a href={source.url} target="_blank" rel="noreferrer">Consultar publicación oficial ↗</a></article>)}</div></section>;
}
