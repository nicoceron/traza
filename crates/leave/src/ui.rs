//! Where somebody takes the whole workspace along.

use http::header;
use maud::html;
use traza_kit::{Error, text::slug, time};
use traza_web::{
    Caller, Out, Page, Response, Routes, Via,
    axum::response::IntoResponse,
    ui::{self, Section, Tone},
};

use crate::{copy, pack::Pack};

const HERE: &str = "/ajustes/espacio";
const ALL: &str = "/ajustes/espacio/todo";
/// Copies that an installation prepares at the same time.
const MOST: usize = 4;

pub fn routes() -> Routes {
    Routes::new().page(HERE, show).page(ALL, all)
}

async fn show(caller: Caller) -> Out<Page> {
    let manages = caller.can("membership:manage");
    let erasing = traza_access::ui::erasing(&caller).await?;
    Ok(Page::new("Descargar o borrar el espacio", Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .body(html! {
            div.stack.sections {
                section {
                    h2 { "Descargar todo" }
                    p {
                        "Un archivo ZIP con cada caso, documento, informe, lista e investigación. "
                        "Descomprímelo y abre «Abrir aquí» en cualquier navegador, sin internet y "
                        "sin Traza."
                    }
                    p {
                        "También trae una hoja de cálculo con las listas y los datos en JSON para "
                        "otro programa. Con muchos documentos tarda unos minutos."
                    }
                    p {
                        "Quien lo descarga ve todo lo que guardó el equipo, también las preguntas "
                        "de cada persona al asistente."
                    }
                    @if manages {
                        div.row { a.btn.main href=(ALL) data-file { "Descargar todo" } }
                    } @else {
                        (ui::note(Tone::Info, "", "Solo quien administra el espacio puede descargarlo completo."))
                    }
                }
                (erasing)
            }
        }))
}

async fn all(caller: Caller) -> Out<Response> {
    caller.require("membership:manage")?;
    if caller.viewer.via == Via::Bearer {
        return Err(
            Error::forbidden("PERSON_REQUIRED", "Esto lo hace una persona desde Traza.").into()
        );
    }
    let tenant = caller.read(|tx| Ok(tx.tenant()?.to_owned()))?;
    let name =
        format!("traza-{}-{}.zip", slug(&caller.viewer.workspace).replace('_', "-"), time::today());
    let (pack, body) = Pack::new();
    let app = caller.app.clone();
    if !app.start("copy", &tenant, MOST, copy::copy(caller, pack)) {
        return Err(Error::conflict(
            "COPY_GOING",
            "Ya se está preparando otra copia. Espera a que termine e intenta de nuevo.",
        )
        .into());
    }
    let headers = [
        (header::CONTENT_TYPE, "application/zip".to_owned()),
        (header::CONTENT_DISPOSITION, format!("attachment; filename=\"{name}\"")),
    ];
    Ok((headers, body).into_response())
}
