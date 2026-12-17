import { SourceCredits } from "../components/SourceCredits";
import { Link } from "@tanstack/react-router";
import { PageIntro } from "../components/ui";

const support = "nicolasceron.d@gmail.com";
export function SupportContact() {
  return <footer className="plan-fine">
    <h2>Soporte y solicitudes</h2>
    <p>Traza es un servicio de Santiago Nicolás Cerón Dimaté, Colombia. Escribe a <a href={"mailto:" + support}>{support}</a> desde tu correo registrado. Indica la organización y el motivo. Para pagos, incluye la referencia del recibo de Polar. Evita enviar contraseñas, números de tarjeta o documentos de identidad.</p>
    <Link to="/suscripcion">Suscripción</Link> · <Link to="/privacidad">Privacidad</Link> · <Link to="/terminos">Términos</Link>
  </footer>;
}

export function TermsScreen() {
  return <>
    <PageIntro eyebrow="Traza · 13 de diciembre de 2026" title="Términos y cancelaciones" description="Condiciones del servicio para organizaciones y equipos."/>
    <article className="plan-fine legal-text">
      <h2>Uso de la información</h2>
      <p>Puedes consultar fuentes públicas y organizar tu seguimiento comercial. El directorio es parcial y los datos pueden cambiar o contener errores. Comprueba en la fuente original la identificación, el estado, los importes y los plazos antes de actuar. Traza no representa al Gobierno ni certifica la idoneidad de un proveedor.</p>
      <h2>Tu organización</h2>
      <p>Al crear un espacio, confirmas que puedes actuar por tu organización. Administra los permisos de tu equipo, protege tu cuenta y carga solo información que estés autorizado a usar. Respeta las licencias de las fuentes y los derechos de terceros. Se prohíben el acoso, la elaboración de perfiles personales, la reventa de datos personales, el acceso sin autorización y las consultas automatizadas que evadan los límites del servicio.</p>
      <h2>Pago y renovación</h2>
      <p>El plan cuesta US$99 por organización al mes. Crear la cuenta es gratuito. Al confirmar la compra en Polar, autorizas el cobro y la renovación automática mensual hasta que canceles. Polar procesa la venta como comerciante registrado y muestra el total y los impuestos aplicables antes del pago.</p>
      <h2>Cancelación, errores y devoluciones</h2>
      <p>El titular puede abrir <Link to="/suscripcion">Suscripción</Link>, elegir «Pagos, facturas y cancelación» y cancelar en Polar antes de la próxima renovación. Si cancelas al final del período, conservarás las funciones de pago hasta la fecha indicada. Sin suscripción activa, el espacio queda en modo de lectura.</p>
      <p>Cancelar la renovación no genera por sí solo una devolución. Si hubo un cobro incorrecto, necesitas una devolución o deseas ejercer un derecho de retracto o reversión, contacta a soporte o a Polar con tu recibo. Se aplican las condiciones de la compra y los derechos que te reconozca la ley.</p>
    </article><SourceCredits/><SupportContact/>
  </>;
}

export function PrivacyScreen() {
  return <>
    <PageIntro eyebrow="Traza · 13 de diciembre de 2026" title="Política de privacidad" description="Cómo tratamos la información de quienes usan Traza y cómo ejercer tus derechos."/>
    <article className="plan-fine legal-text">
      <h2>Responsable y contacto de privacidad</h2>
      <p>Santiago Nicolás Cerón Dimaté · Carrera 55A # 188-41, Bogotá D.C., Colombia · <a href="tel:+573132340197">+57 313 234 0197</a>. El responsable comparte el canal de privacidad con Cobrify. Escribe a <a href="mailto:datos@cobrify.co?subject=Privacidad%20Traza">datos@cobrify.co</a> e indica que tu solicitud corresponde a Traza.</p>
      <h2>Datos y finalidades</h2>
      <p>Santiago Nicolás Cerón Dimaté es responsable del tratamiento de los datos de tu cuenta. Usamos el identificador y correo verificado de Google para iniciar sesión y asignar permisos. Guardamos la organización, las invitaciones, los registros de actividad y el trabajo que tu equipo incorpora para prestar el servicio, investigar incidentes y atender solicitudes.</p>
      <p>Las búsquedas de contratación y empresas pueden enviar filtros a Datos Abiertos Colombia. No incluyas información privada en los filtros públicos. Al cargar mapas base, OpenStreetMap puede recibir tu dirección IP y la zona consultada. Los registros publicados pueden contener nombres o identificadores. Úsalos únicamente para una finalidad legítima y verifica cualquier coincidencia. Puedes solicitar la revisión de un registro en Traza y la rectificación del original ante la entidad que lo publicó.</p>
      <h2>Documentos e informes privados</h2>
      <p>Si subes un archivo o respondes a una solicitud de una organización, esa organización podrá usar el archivo para revisar el caso. Traza lo mantiene en cuarentena hasta que el antivirus lo verifique. Procesamos los PDF en nuestro servidor para extraer el texto disponible. El equipo autorizado puede revisar la información y generar informes descargables. No adjuntes contraseñas, datos sensibles ni información de terceros sin autorización.</p>
      <p>La eliminación de un archivo no retira las copias que otras personas ya descargaron. Pueden conservarse constancias de la operación, informes anteriores y copias de recuperación durante el plazo aplicable. Si necesitas que revisemos un registro, usa el contacto de privacidad.</p>
      <h2>Acceso y proveedores</h2>
      <p>Los integrantes autorizados de tu organización pueden consultar el trabajo compartido según su rol. La aplicación procesa los datos en un servidor administrado por Traza. Cloudflare entrega el sitio, conecta las solicitudes al servidor, guarda copias de respaldo y procesa datos técnicos como la dirección IP. También mantenemos una copia de recuperación fuera de Cloudflare. Usamos cookies de sesión necesarias para el acceso. Google gestiona la autenticación. Polar recibe el correo y una referencia de la organización para gestionar la compra y nos comunica su estado. Traza no almacena el número de tu tarjeta.</p>
      <p>Estos proveedores pueden procesar información fuera de Colombia. Consulta las políticas de <a href="https://policies.google.com/privacy">Google</a>, <a href="https://www.cloudflare.com/privacypolicy/">Cloudflare</a> y <a href="https://polar.sh/legal/privacy-policy">Polar</a>.</p>
      <h2>Conservación y derechos</h2>
      <p>Conservamos la información mientras sea necesaria para operar el espacio, permitir su consulta, resolver reclamaciones o cumplir obligaciones legales. Cancelar el pago no borra el espacio. Puedes pedir acceso gratuito, actualización, rectificación, prueba de autorización, información sobre el uso, supresión o revocación cuando proceda. Para presentar una consulta o reclamo, indica tu nombre, un medio de respuesta, los registros afectados y los hechos. Verificaremos tu identidad o representación. Evita enviar documentos sensibles por correo.</p>
      <p>Atendemos consultas en un máximo de 10 días hábiles y reclamos completos en 15 días hábiles. Si es necesaria una prórroga, te informaremos del motivo y la fecha prevista antes del vencimiento. La extensión máxima es de 5 días hábiles para consultas y 8 para reclamos. Una vez agotado el trámite aplicable puedes acudir a la Superintendencia de Industria y Comercio. Consulta la <a href="https://www.funcionpublica.gov.co/eva/gestornormativo/norma.php?i=49981">Ley 1581 de 2012</a>.</p>
      <p>Esta versión rige desde el 13 de diciembre de 2026. Las bases de datos se mantienen durante el tiempo necesario para las finalidades indicadas. Las copias de recuperación diarias rotan en siete posiciones. Una interrupción puede retrasar su reemplazo.</p>
    </article><SupportContact/>
  </>;
}
