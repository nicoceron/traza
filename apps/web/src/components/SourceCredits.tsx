export const unList = "https://main.un.org/securitycouncil/en/content/un-sc-consolidated-list";
export const boundariesCredit = 'Límites adaptados de IGAC vía <a href="https://www.geoboundaries.org/">geoBoundaries</a> · DIVIPOLA · <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>';

export function ManualUN() {
  return <p>La lista de la ONU requiere una <a target="_blank" rel="noreferrer" href={unList}>consulta manual en el sitio del Consejo de Seguridad</a>. Traza no envía el nombre ni incorpora el resultado. Una revisión pendiente no equivale a una verificación sin coincidencias.</p>;
}

export function SourceCredits() {
  return <section id="fuentes" className="plan-fine legal-text">
    <h2>Fuentes, créditos y licencias</h2>
    <p>La suscripción cubre el espacio de trabajo y las herramientas de análisis. Cada publicación conserva sus propias condiciones. Una ficha del catálogo permite localizar una fuente y no acredita permiso para reproducir sus datos.</p>
    <p>Traza selecciona campos, normaliza etiquetas, cruza identificadores y calcula agregados. Los siguientes datos y sus adaptaciones se ofrecen bajo <a href="https://creativecommons.org/licenses/by-sa/4.0/deed.es">CC BY-SA 4.0</a>. Puedes reutilizarlos con fines comerciales. Al compartirlos, conserva los créditos y enlaces, indica los cambios y ofrece tus adaptaciones bajo la misma licencia. Esto no incluye notas privadas, software ni derechos sobre datos personales.</p>
    <ul>
      <li>Colombia Compra Eficiente · SECOP II · <a href="https://www.datos.gov.co/d/9sue-ezhx">Planes de adquisiciones</a>, <a href="https://www.datos.gov.co/d/p6dx-8zbt">procesos</a>, <a href="https://www.datos.gov.co/d/jbjy-vk9h">contratos</a> y <a href="https://www.datos.gov.co/d/qmzu-gj57">proveedores registrados</a>.</li>
      <li>Superintendencia de Sociedades · <a href="https://www.datos.gov.co/d/6cat-2gcs">Empresas más grandes del país</a>. El directorio cubre solo esta publicación.</li>
      <li>UPRA · <a href="https://www.datos.gov.co/d/uejq-wxrr">Evaluaciones Agropecuarias Municipales</a>. MinCIT · <a href="https://www.datos.gov.co/d/thwd-ivmp">Registro Nacional de Turismo</a>.</li>
    </ul>
    <p>Fuente: Departamento Administrativo Nacional de Estadística: <a href="https://www.dane.gov.co/">www.dane.gov.co</a>. Traza compara estadísticas publicadas por territorio y periodo. Consulta las <a href="https://www.dane.gov.co/index.php/servicios-al-ciudadano/tramites/ayudas-de-navegabilidad/politica-de-uso">condiciones del DANE</a> y las del <a href="https://geoportal.dane.gov.co/acerca-del-geoportal/licencia-y-condiciones-de-uso/">Geoportal</a>.</p>
    <p>Límites departamentales simplificados de IGAC por <a href="https://www.geoboundaries.org/">geoBoundaries gbOpen</a>, adaptados a los códigos DIVIPOLA por Traza bajo <a href="https://creativecommons.org/licenses/by/4.0/deed.es">CC BY 4.0</a>. Cuando se muestra el mapa base, © <a href="https://www.openstreetmap.org/copyright">colaboradores de OpenStreetMap</a>.</p>
    <p>La consulta por nombre compara organizaciones con la <a href="https://ofac.treasury.gov/sanctions-list-service">lista SDN del Departamento del Tesoro de EE. UU.</a> y sus alias. Verifica cada posible coincidencia en la fuente. Ninguna entidad pública avala las conclusiones de Traza.</p>
    <ManualUN />
  </section>;
}
