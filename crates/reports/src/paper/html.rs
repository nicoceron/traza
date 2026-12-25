//! The document as a page: inside the application, and as one file that opens anywhere.

use std::sync::LazyLock;

use base64::{Engine as _, prelude::BASE64_STANDARD};
use maud::DOCTYPE;
use traza_web::{Html, assets, html};

use super::Paper;

/// Name of the style sheet of a report among the assets of the application.
pub const STYLE: &str = "informe.css";
const FONT: &str = "archivo.woff2";
const OPENING: &str = "<article class=\"informe\"";
const CLOSING: &str = "</article>";

/// Everything the file needs to look like the page, with the font inside. A saved report must
/// not ask anyone for anything when it is opened.
static LOOK: LazyLock<String> = LazyLock::new(|| {
    let bytes = |name| assets::find(name).map(|asset| asset.bytes).unwrap_or_default();
    let sheets = ["traza.css", STYLE].map(|name| String::from_utf8_lossy(bytes(name)));
    let font = format!("data:font/woff2;base64,{}", BASE64_STANDARD.encode(bytes(FONT)));
    sheets.join("\n").replace(&assets::url(FONT), &font)
});

/// What reaches the browser from a file: its own look, and nothing else.
const POLICY: &str = "default-src 'none'; style-src 'unsafe-inline'; font-src data:; img-src data:";

pub fn style() -> &'static str {
    &LOOK
}

/// The document itself. `alone` when no other title is above it.
pub fn article(paper: &Paper, alone: bool) -> Html {
    html! {
        article.informe {
            header {
                p.issuer { b { (paper.issuer) } span { (paper.edition) } }
                p.genre { (paper.kind) }
                @if alone { h1 { (paper.title) } } @else { p.title { (paper.title) } }
            }
            @for part in &paper.parts {
                section { h2 { (part.name) } div { (part.body) } }
            }
        }
    }
}

/// The whole report in one file.
pub fn file(paper: &Paper) -> String {
    let page = html! {
        (DOCTYPE)
        html lang="es-CO" {
            head {
                meta charset="utf-8";
                meta name="viewport" content="width=device-width, initial-scale=1";
                meta name="robots" content="noindex";
                meta http-equiv="Content-Security-Policy" content=(POLICY);
                title { (paper.title) }
                style { (Html::from_already_escaped(LOOK.clone())) }
            }
            body.alone { main { (article(paper, true)) } }
        }
    };
    page.into_string()
}

/// The document inside a stored file, exactly as it was issued. Files of the earlier
/// application have another shape and give nothing.
pub fn stored(file: &[u8]) -> Option<Html> {
    let file = std::str::from_utf8(file).ok()?;
    let start = file.find(OPENING)?;
    let end = file.rfind(CLOSING)? + CLOSING.len();
    file.get(start..end).map(|article| Html::from_already_escaped(article.to_owned()))
}
