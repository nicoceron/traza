//! Terms and privacy. The text is a commitment with whoever uses the hosted service: change it
//! together with its date, and with [`crate::workspace::TERMS`] when it says something new.

use traza_db::COPY_DAYS;
use traza_mail::mailer;
use traza_web::{Html, Page, Routes, Shared, axum::extract::State, html, ui::Section};

use crate::{
    leaving::DAYS,
    oidc::Provider,
    operator::{Operator, operator},
    plan::{plans, term::PATIENCE},
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/terminos", terms).page("/privacidad", privacy)
}

fn page(path: &str, title: &str, lead: &str, body: Html) -> Page {
    Page::new(title, Section::None)
        .lead(lead)
        .description(lead)
        .canonical(path)
        .body(html! { article.stack.sections.narrow { (body) } })
}

fn version() -> Html {
    html! { p { "Versión del 25 de diciembre de 2026" } }
}

pub(super) fn outside(href: &str, text: &str) -> Html {
    html! { a href=(href) rel="noopener noreferrer" target="_blank" { (text) } }
}

fn dataset(id: &str, name: &str) -> Html {
    outside(&format!("https://www.datos.gov.co/d/{id}"), name)
}

fn support(operator: &Operator) -> Html {
    html! {
        section id="contacto" {
            h2 { "Soporte y solicitudes" }
            p {
                "Traza es un servicio de " (operator.name) ". Escribe a "
                a href=(format!("mailto:{}", operator.support)) { (operator.support) }
                " desde tu correo registrado. Indica la organización y el motivo. Para pagos, incluye la referencia del recibo de Polar. Evita enviar contraseñas, números de tarjeta o documentos de identidad."
            }
        }
    }
}

async fn terms(State(app): State<Shared>) -> Page {
    let Some(operator) = operator(&app) else { return own_terms() };
    page(
        "/terminos",
        "Términos y cancelaciones",
        "Condiciones del servicio para organizaciones y equipos.",
        html! {
            (version())
            (using())
            section {
                h2 { "Tu organización" }
                p { "Al crear un espacio, confirmas que puedes actuar por tu organización. Administra los permisos de tu equipo, protege tu cuenta y carga solo información que estés autorizado a usar. Respeta las licencias de las fuentes y los derechos de terceros. Se prohíben el acoso, la elaboración de perfiles personales, la reventa de datos personales, el acceso sin autorización y las consultas automatizadas que evadan los límites del servicio." }
            }
            (payment())
            (leaving())
            (credits())
            (support(operator))
        },
    )
}

/// What an installation without customers says: whoever keeps it answers for it.
fn own_terms() -> Page {
    page(
        "/terminos",
        "Condiciones de uso",
        "Qué puedes esperar de los datos y quién responde por esta instalación.",
        html! {
            (using())
            section id="contacto" {
                h2 { "Quién responde" }
                p { "Esta instalación de Traza la administra quien la puso en este computador o en el servidor de tu organización. Pregúntale a esa persona por los permisos, las copias y lo que está guardado aquí." }
            }
            (credits())
        },
    )
}

fn using() -> Html {
    html! {
        section {
            h2 { "Uso de la información" }
            p { "Puedes consultar fuentes públicas y organizar tu seguimiento comercial. El directorio es parcial y los datos pueden cambiar o contener errores. Comprueba en la fuente original la identificación, el estado, los importes y los plazos antes de actuar. Traza no representa al Gobierno ni certifica la idoneidad de un proveedor." }
        }
    }
}

fn payment() -> Html {
    let (trial, days) = plans().trial();
    html! {
        section {
            h2 { "Planes, pago y renovación" }
            p {
                "Los planes, sus precios y sus límites están en " a href="/planes" { "Planes" }
                ". Crear la cuenta es gratuito. El primer espacio que abres trae " (days) " días del plan " (trial.name)
                " sin dar una tarjeta, y al terminar no se cobra nada."
            }
            p { "Al confirmar la compra en Polar, autorizas el cobro y la renovación automática, cada mes o cada año según lo que elijas, hasta que canceles. Polar procesa la venta como comerciante registrado y muestra el total y los impuestos aplicables antes del pago." }
            p { "Si pasas a un plan más grande, el cambio es ese mismo día y pagas la diferencia. Si pasas a uno más pequeño, el cambio llega con la siguiente renovación. Quien se suscribió antes de que hubiera planes conserva su precio y lo que incluía." }
            p { "Al llegar a un límite de tu plan se detiene solo ese uso, hasta el mes siguiente o hasta que cambies de plan. No se borra nada ni se cobra de más." }
        }
    }
}

fn leaving() -> Html {
    html! {
        section {
            h2 { "Cancelación, errores y devoluciones" }
            p {
                "Quien paga puede abrir " a href="/suscripcion" { "Suscripción" }
                ", elegir «Pagos y recibos» y cancelar en Polar antes de la próxima renovación. Conserva el plan hasta el final de lo que ya pagó. Después el espacio queda en modo de lectura, y todo lo guardado se puede leer y descargar."
            }
            p { "Si un cobro no pasa, Traza lo avisa y quedan " (PATIENCE.num_days()) " días para arreglarlo antes de que el espacio quede en modo de lectura." }
            p {
                "Quien administra el espacio puede descargar todo en un archivo y pedir que se borre, desde "
                a href="/ajustes/espacio" { "Descargar o borrar el espacio" }
                ". El borrado llega " (DAYS) " días después de pedirlo, y hasta ese día cualquiera que lo administre puede detenerlo. Al final queda un comprobante que se abre con un enlace. Si el espacio ya está cerrado, pídelo a soporte por escrito."
            }
            p { "Cancelar la renovación no genera por sí solo una devolución. Si hubo un cobro incorrecto, necesitas una devolución o deseas ejercer un derecho de retracto o reversión, contacta a soporte o a Polar con tu recibo. Se aplican las condiciones de la compra y los derechos que te reconozca la ley." }
        }
    }
}

/// The licences of the sources ask for these credits.
fn credits() -> Html {
    html! {
        section id="fuentes" {
            h2 { "Fuentes, créditos y licencias" }
            p { "Cada publicación conserva sus propias condiciones. Una ficha del catálogo permite localizar una fuente y no acredita permiso para reproducir sus datos." }
            p {
                "Traza selecciona campos, normaliza etiquetas, cruza identificadores y calcula agregados. Los siguientes datos y sus adaptaciones se ofrecen bajo "
                (outside("https://creativecommons.org/licenses/by-sa/4.0/deed.es", "CC BY-SA 4.0"))
                ". Puedes reutilizarlos con fines comerciales. Al compartirlos, conserva los créditos y enlaces, indica los cambios y ofrece tus adaptaciones bajo la misma licencia. Esto no incluye notas privadas, software ni derechos sobre datos personales."
            }
            ul {
                li { "Colombia Compra Eficiente, SECOP II. " (dataset("9sue-ezhx", "Planes de adquisiciones")) ", " (dataset("p6dx-8zbt", "procesos")) ", " (dataset("jbjy-vk9h", "contratos")) ", " (dataset("uymx-8p3j", "facturas y pagos")) " y " (dataset("qmzu-gj57", "proveedores registrados")) "." }
                li { "Superintendencia de Sociedades. " (dataset("6cat-2gcs", "Empresas más grandes del país")) ". El directorio cubre solo esta publicación." }
                li { "UPRA. " (dataset("uejq-wxrr", "Evaluaciones Agropecuarias Municipales")) "." }
                li { "MinCIT. " (dataset("thwd-ivmp", "Registro Nacional de Turismo")) "." }
            }
            p {
                "Fuente Departamento Administrativo Nacional de Estadística, " (outside("https://www.dane.gov.co/", "www.dane.gov.co"))
                ". Traza compara estadísticas publicadas por territorio y periodo. Consulta las "
                (outside("https://www.dane.gov.co/index.php/servicios-al-ciudadano/tramites/ayudas-de-navegabilidad/politica-de-uso", "condiciones del DANE"))
                " y las del " (outside("https://geoportal.dane.gov.co/acerca-del-geoportal/licencia-y-condiciones-de-uso/", "Geoportal")) "."
            }
            p {
                "Límites departamentales simplificados de IGAC por " (outside("https://www.geoboundaries.org/", "geoBoundaries gbOpen"))
                ", adaptados a los códigos DIVIPOLA por Traza bajo " (outside("https://creativecommons.org/licenses/by/4.0/deed.es", "CC BY 4.0")) "."
            }
            p {
                "La consulta por nombre compara organizaciones con la "
                (outside("https://ofac.treasury.gov/sanctions-list-service", "lista SDN del Departamento del Tesoro de EE. UU."))
                " y sus alias. Verifica cada posible coincidencia en la fuente. Ninguna entidad pública avala las conclusiones de Traza."
            }
            p {
                "La lista de la ONU requiere una "
                (outside("https://main.un.org/securitycouncil/en/content/un-sc-consolidated-list", "consulta manual en el sitio del Consejo de Seguridad"))
                ". Una revisión pendiente no equivale a una verificación sin coincidencias."
            }
        }
    }
}

async fn privacy(State(app): State<Shared>) -> Page {
    let Some(operator) = operator(&app) else { return own_privacy(&app) };
    let subject = format!("mailto:{}?subject=Privacidad%20Traza", operator.privacy);
    page(
        "/privacidad",
        "Política de privacidad",
        "Cómo tratamos la información de quienes usan Traza y cómo ejercer tus derechos.",
        html! {
            (version())
            section {
                h2 { "Responsable y contacto de privacidad" }
                p {
                    (operator.name) ", " (operator.address)
                    @if let Some(phone) = &operator.phone {
                        ", " a href=(format!("tel:{}", phone.replace(' ', ""))) { (phone) }
                    }
                    ". " @if let Some(note) = &operator.privacy_note { (note) " " }
                    "Escribe a " a href=(subject) { (operator.privacy) } " e indica que tu solicitud corresponde a Traza."
                }
            }
            (purposes(operator))
            section {
                h2 { "Documentos e informes privados" }
                p { "Si subes un archivo o respondes a una solicitud de una organización, esa organización podrá usar el archivo para revisar el caso. Traza lo mantiene en cuarentena hasta que lo verifique. Procesamos los PDF en nuestro servidor para extraer el texto disponible. El equipo autorizado puede revisar la información y generar informes descargables. No adjuntes contraseñas, datos sensibles ni información de terceros sin autorización." }
                p { "La eliminación de un archivo no retira las copias que otras personas ya descargaron. Pueden conservarse constancias de la operación, informes anteriores y copias de recuperación durante el plazo aplicable. Si necesitas que revisemos un registro, usa el contacto de privacidad." }
            }
            (providers())
            (rights())
            (support(operator))
        },
    )
}

/// What leaves an installation that somebody keeps for their own team, and to whom.
fn own_privacy(app: &Shared) -> Page {
    let provider = app.find::<Provider>().map(Provider::name);
    page(
        "/privacidad",
        "Privacidad",
        "Lo que guardas aquí se queda en esta instalación. Quien hizo Traza no lo recibe ni puede verlo.",
        html! {
            section {
                h2 { "Qué sale de esta instalación" }
                ul {
                    li { "Con las consultas en vivo encendidas, las palabras y los filtros de cada búsqueda llegan a la fuente oficial que la responde. No llevan tu nombre ni el de tu organización." }
                    @if let Some(provider) = provider { li { (provider) " confirma quién eres cuando entras con tu cuenta." } }
                    @if mailer(app).is_some() { li { "El servicio de correo de esta instalación entrega las invitaciones, los enlaces para entrar y los avisos." } }
                    li { "El asistente funciona solo si alguien lo enciende. Entonces Anthropic recibe cada pregunta y los registros que hacen falta para responderla." }
                }
            }
            section id="contacto" {
                h2 { "Quién responde por los datos" }
                p { "Quien administra esta instalación decide qué se guarda, por cuánto tiempo y quién lo ve. Si tus datos están aquí, pídele a esa persona que te los muestre, los corrija o los elimine." }
                p { "Quien administra el espacio puede descargar todo lo que el equipo guardó, también las preguntas de cada persona al asistente." }
                p { "Traza guarda una copia diaria de la base de datos durante " (COPY_DAYS) " días en la misma carpeta." }
            }
        },
    )
}

fn purposes(operator: &Operator) -> Html {
    html! {
        section {
            h2 { "Datos y finalidades" }
            p { (operator.name) " es responsable del tratamiento de los datos de tu cuenta. Usamos tu nombre, el correo que confirmas con Google o con un enlace y el identificador de tu cuenta de Google para iniciar sesión, mostrar quién hizo cada cosa, asignar permisos y mandarte los avisos que pidas. Guardamos la organización, las invitaciones, los registros de actividad y el trabajo que tu equipo incorpora para prestar el servicio, investigar incidentes y atender solicitudes." }
            p { "Las búsquedas de contratación y empresas pueden enviar filtros a Datos Abiertos Colombia. No incluyas información privada en los filtros públicos. Los registros publicados pueden contener nombres o identificadores. Úsalos únicamente para una finalidad legítima y verifica cualquier coincidencia. Puedes solicitar la revisión de un registro en Traza y la rectificación del original ante la entidad que lo publicó." }
        }
    }
}

fn providers() -> Html {
    html! {
        section id="proveedores" {
            h2 { "Acceso y proveedores" }
            p { "Los integrantes autorizados de tu organización pueden consultar el trabajo compartido según su rol. Quien administra el espacio puede descargarlo completo, también las preguntas que cada persona le hizo al asistente. La aplicación procesa los datos en un servidor administrado por Traza. Cloudflare entrega el sitio, conecta las solicitudes al servidor, guarda copias de respaldo y procesa datos técnicos como la dirección IP. También mantenemos una copia de recuperación fuera de Cloudflare. Usamos cookies de sesión necesarias para el acceso. Google confirma quién eres si entras con tu cuenta. Cloudflare entrega los correos que Traza envía, como el enlace para entrar, una invitación o un aviso, y esos correos no llevan imágenes ni otra forma de saber si los abriste. Polar recibe el correo y una referencia de la organización para gestionar la compra y nos comunica su estado. Traza no almacena el número de tu tarjeta." }
            p { "El asistente funciona solo cuando quien administra la instalación lo enciende. Al hacerle una pregunta, Anthropic recibe esa pregunta y los registros que hacen falta para responderla, y puede conservarlos hasta 30 días. Si nadie le pregunta, no recibe nada." }
            p {
                "Estos proveedores pueden procesar información fuera de Colombia. Consulta las políticas de "
                (outside("https://policies.google.com/privacy", "Google")) ", "
                (outside("https://www.cloudflare.com/privacypolicy/", "Cloudflare")) ", "
                (outside("https://polar.sh/legal/privacy-policy", "Polar")) " y "
                (outside("https://www.anthropic.com/legal/privacy", "Anthropic")) "."
            }
        }
    }
}

fn rights() -> Html {
    html! {
        section {
            h2 { "Conservación y derechos" }
            p { "Conservamos la información mientras sea necesaria para operar el espacio, permitir su consulta, resolver reclamaciones o cumplir obligaciones legales. Cancelar el pago no borra el espacio. Puedes pedir acceso gratuito, actualización, rectificación, prueba de autorización, información sobre el uso, supresión o revocación cuando proceda. Para presentar una consulta o reclamo, indica tu nombre, un medio de respuesta, los registros afectados y los hechos. Verificaremos tu identidad o representación. Evita enviar documentos sensibles por correo." }
            p {
                "Quien administra un espacio puede borrarlo completo desde sus ajustes. Pasados " (DAYS) " días se borra todo lo guardado, con los datos de sus personas, y " (COPY_DAYS) " días después desaparece de las copias de respaldo. Quedan un comprobante cifrado que solo abre quien tiene su enlace, una marca que no dice quién eres para que la prueba gratis sea una vez por persona, y los recibos que guarda Polar."
            }
            p {
                "Atendemos consultas en un máximo de 10 días hábiles y reclamos completos en 15 días hábiles. Si es necesaria una prórroga, te informaremos del motivo y la fecha prevista antes del vencimiento. La extensión máxima es de 5 días hábiles para consultas y 8 para reclamos. Una vez agotado el trámite aplicable puedes acudir a la Superintendencia de Industria y Comercio. Consulta la "
                (outside("https://www.funcionpublica.gov.co/eva/gestornormativo/norma.php?i=49981", "Ley 1581 de 2012")) "."
            }
            p { "Esta versión rige desde el 25 de diciembre de 2026. Las bases de datos se mantienen durante el tiempo necesario para las finalidades indicadas. Las copias de recuperación diarias se conservan " (COPY_DAYS) " días." }
        }
    }
}
