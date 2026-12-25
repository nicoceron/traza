//! Everything that can be adjusted, in one list.

use traza_web::{
    Caller, Mode, Out, Page, Response, Routes,
    axum::response::IntoResponse,
    html,
    ui::{self, Section},
};

use crate::{RELEASE, start::Stop};

pub(super) fn routes() -> Routes {
    Routes::new().page("/ajustes", settings).form("/ajustes/apagar", close)
}

struct Entry {
    href: &'static str,
    title: &'static str,
    about: &'static str,
    permission: Option<&'static str>,
    /// It only means something where the workspaces pay for themselves.
    sold: bool,
}

const fn entry(href: &'static str, title: &'static str, about: &'static str) -> Entry {
    Entry { href, title, about, permission: None, sold: false }
}

const fn guarded(
    href: &'static str,
    title: &'static str,
    about: &'static str,
    permission: &'static str,
) -> Entry {
    Entry { href, title, about, permission: Some(permission), sold: false }
}

const fn sold(entry: Entry) -> Entry {
    Entry { sold: true, ..entry }
}

const GROUPS: &[(&str, &[Entry])] = &[
    (
        "Tu espacio",
        &[
            entry("/team", "Equipo", "Quién entra y qué puede hacer cada persona."),
            sold(entry("/suscripcion", "Suscripción", "Tu plan, tus recibos y cómo cancelarlo.")),
            guarded(
                "/usage",
                "Uso",
                "Cuánto ha consumido tu equipo y cuánto le queda.",
                "usage:read",
            ),
            entry("/ajustes/correos", "Correos", "Qué te escribe Traza, a qué hora y a dónde."),
            sold(guarded(
                "/ajustes/clientes",
                "Clientes",
                "Quién abrió un espacio, qué plan tiene y hasta cuándo.",
                "organization:create",
            )),
            guarded(
                "/integrations",
                "Integraciones",
                "Claves para tus sistemas y avisos automáticos.",
                "api_client:create",
            ),
            entry(
                "/support",
                "Ayuda",
                "Si todo está funcionando y lo que tu equipo ha preguntado.",
            ),
            guarded(
                "/ajustes/espacio",
                "Descargar o borrar el espacio",
                "Llévate todo lo que guardaste en un archivo que abre sin Traza.",
                "membership:manage",
            ),
        ],
    ),
    (
        "Cómo se decide",
        &[
            guarded(
                "/policies",
                "Políticas de verificación",
                "Qué hay que revisar antes de aprobar.",
                "case:read",
            ),
            guarded(
                "/kyb-templates",
                "Plantillas de solicitud",
                "Lo que le pides a una empresa antes de contratarla.",
                "kyb:template",
            ),
            guarded(
                "/lists",
                "Listas propias",
                "Empresas que tu equipo quiere vigilar o evitar.",
                "private_list:screen",
            ),
            guarded(
                "/identity",
                "Registros parecidos",
                "Decide si dos registros son la misma empresa.",
                "identity:review",
            ),
            guarded(
                "/lifecycle",
                "Conservación de casos",
                "Hasta cuándo se guarda un caso y quién ordena que no se borre.",
                "case:lifecycle",
            ),
        ],
    ),
    (
        "Datos",
        &[
            entry(
                "/datos",
                "De dónde salen los datos",
                "En vivo, de ejemplo o apagados, y las copias completas.",
            ),
            guarded(
                "/ajustes/asistente",
                "Asistente",
                "Enciende a Claude para que responda preguntas, y di cuánto puede gastar.",
                "source:operate",
            ),
            guarded(
                "/source-operations",
                "Operación de fuentes",
                "Pausa una fuente que está fallando y vuelve a abrirla.",
                "source:operate",
            ),
            guarded(
                "/meaning-review",
                "Significado de las columnas",
                "Confirma lo que quiere decir cada dato.",
                "semantics:review",
            ),
        ],
    ),
];

async fn settings(caller: Caller) -> Out<Page> {
    let local = caller.cfg.mode == Mode::Local;
    let sells = traza_access::sells(&caller);
    let shown = |entry: &&Entry| {
        entry.permission.is_none_or(|needed| caller.can(needed)) && (sells || !entry.sold)
    };
    Ok(Page::new("Ajustes", Section::Settings).body(html! {
        @for (title, entries) in GROUPS {
            @if entries.iter().any(|entry| shown(&entry)) {
                section {
                    h2 { (title) }
                    ul.items {
                        @for entry in entries.iter().filter(shown) {
                            li { div { h3 { a href=(entry.href) { (entry.title) } } p { (entry.about) } } }
                        }
                    }
                }
            }
        }
        section {
            h2 { "Esta instalación" }
            p {
                "Traza " (RELEASE) ". "
                @if local { "Todo lo que guardas está en " code { (caller.cfg.data.display()) } "." }
            }
            @if local {
                p { "Para guardar una copia de todo, escribe " code { "traza copia" } " en la terminal." }
                (ui::button_dialog("apagar", "Apagar Traza", ""))
                (ui::dialog("apagar", "Apagar Traza", html! {
                    p { "Se cierra el programa en este computador. Lo que guardaste sigue ahí la próxima vez." }
                    form method="post" action="/ajustes/apagar" data-native { (ui::submit("Apagar")) }
                }))
            }
        }
    }))
}

/// Only who sits at the computer can close the program.
async fn close(caller: Caller) -> Out<Response> {
    if caller.cfg.mode != Mode::Local {
        return Err(traza_kit::Error::forbidden(
            "PERMISSION_DENIED",
            "Una instalación compartida se apaga desde su servidor.",
        )
        .into());
    }
    caller.get::<Stop>().now();
    Ok(Page::new("Traza se apagó", Section::None)
        .plain()
        .lead("Puedes cerrar esta pestaña. Para volver, abre Traza de nuevo.")
        .into_response())
}
