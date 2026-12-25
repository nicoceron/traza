//! How a letter looks: once as plain text and once as a page with its styles written in place,
//! because mail programs drop everything else. It loads nothing from the internet, so reading it
//! tells nobody that somebody read it.

use std::fmt::Write;

use maud::{DOCTYPE, Html, html};

use crate::letter::{Change, Letter, Part};

const FONT: &str = "font-family:Archivo,Helvetica,Arial,sans-serif;";
const BODY: &str = "margin:0;padding:0;background:#edf2ee;";
const SHEET: &str = "width:100%;max-width:600px;background:#ffffff;border-collapse:collapse;";
const BAND: &str =
    "background:#14342b;padding:14px 28px;font-size:19px;font-weight:700;color:#ffffff;";
const MAIN: &str = "padding:28px;font-size:16px;line-height:1.55;color:#14342b;";
const TITLE: &str =
    "margin:0 0 18px;font-size:23px;line-height:1.25;font-weight:700;color:#14342b;";
const TEXT: &str = "margin:0 0 16px;";
const HEADING: &str = "margin:26px 0 10px;font-size:18px;line-height:1.3;font-weight:700;";
const LINK: &str = "color:#1b659a;";
const BUTTON: &str = "display:inline-block;padding:12px 22px;background:#14342b;border-radius:4px;\
color:#ffffff;font-weight:600;text-decoration:none;";
const CELL: &str = "padding:4px 16px 4px 0;vertical-align:top;";
const FOOT: &str = "padding:18px 28px 24px;border-top:1px solid #cfdad3;font-size:14px;\
line-height:1.5;color:#3f5b51;";
const SOURCE: &str = "font-size:14px;color:#3f5b51;";
/// Text that a mailbox shows next to the subject and the letter itself does not.
const HIDDEN: &str = "display:none;max-height:0;overflow:hidden;";

/// The letter as a page.
pub(crate) fn page(letter: &Letter) -> String {
    let first = letter.parts.iter().find_map(|part| match part {
        Part::Text(text) => Some(text.as_str()),
        _ => None,
    });
    html! {
        (DOCTYPE)
        html lang="es" {
            head {
                meta charset="utf-8";
                meta name="viewport" content="width=device-width";
                meta name="color-scheme" content="light";
                title { (letter.subject) }
            }
            body style=(BODY) {
                @if let Some(first) = first { div style=(HIDDEN) { (first) } }
                table role="presentation" width="100%" cellpadding="0" cellspacing="0" {
                    tr { td align="center" style={ (FONT) "padding:24px 12px;" } {
                        table role="presentation" align="center" cellpadding="0" cellspacing="0" style=(SHEET) {
                            tr { td style={ (FONT) (BAND) } { "Traza" } }
                            tr { td style={ (FONT) (MAIN) } {
                                h1 style=(TITLE) { (letter.subject) }
                                @for part in &letter.parts { (shown(part)) }
                            } }
                            tr { td style={ (FONT) (FOOT) } { (end(letter)) } }
                        }
                    } }
                }
            }
        }
    }
    .into_string()
}

fn shown(part: &Part) -> Html {
    match part {
        Part::Text(text) => html! { p style=(TEXT) { (text) } },
        Part::Button { text, href } => {
            html! { p style="margin:22px 0;" { a href=(href) style=(BUTTON) { (text) } } }
        }
        Part::Heading { text, href } => html! {
            h2 style=(HEADING) {
                @match href {
                    Some(href) => a href=(href) style=(LINK) { (text) },
                    None => (text),
                }
            }
        },
        Part::Change(change) => html! {
            p style=(TEXT) {
                strong { (change.what) }
                @match &change.about {
                    Some((name, Some(href))) => { br; a href=(href) style=(LINK) { (name) } },
                    Some((name, None)) => { br; (name) },
                    None => {},
                }
                @if let Some(detail) = &change.detail { br; (detail) }
                @if let Some(before) = &change.before { br; "Antes: " (before) }
                @if let Some(now) = &change.now { br; "Ahora: " strong { (now) } }
                @if let Some((name, href)) = &change.source {
                    br; span style=(SOURCE) { "Fuente: " a href=(href) style=(LINK) { (name) } }
                }
            }
        },
        Part::Facts(rows) => html! {
            table cellpadding="0" cellspacing="0" style="margin:0 0 16px;border-collapse:collapse;" {
                @for (name, value) in rows {
                    tr {
                        th align="left" style={ (FONT) (CELL) "font-weight:600;" } { (name) }
                        td style={ (FONT) (CELL) } { (value) }
                    }
                }
            }
        },
    }
}

fn end(letter: &Letter) -> Html {
    html! {
        @if let Some(reason) = &letter.reason { (reason) }
        @if let Some(stop) = &letter.stop {
            " " a href=(stop) style=(LINK) { "Dejar de recibir estos correos" }
        }
    }
}

fn written(out: &mut String, change: &Change) -> std::fmt::Result {
    writeln!(out, "{}", change.what)?;
    if let Some((name, href)) = &change.about {
        writeln!(out, "{name}")?;
        if let Some(href) = href {
            writeln!(out, "{href}")?;
        }
    }
    if let Some(detail) = &change.detail {
        writeln!(out, "{detail}")?;
    }
    if let Some(before) = &change.before {
        writeln!(out, "Antes: {before}")?;
    }
    if let Some(now) = &change.now {
        writeln!(out, "Ahora: {now}")?;
    }
    if let Some((name, href)) = &change.source {
        writeln!(out, "Fuente: {name}, {href}")?;
    }
    Ok(())
}

/// The same letter for whoever reads mail without pages.
pub(crate) fn plain(letter: &Letter) -> String {
    let mut out = format!("{}\n", letter.subject);
    for part in &letter.parts {
        out.push('\n');
        // Writing to a text never fails.
        let _ = match part {
            Part::Text(text) => writeln!(out, "{text}"),
            Part::Button { text, href } => writeln!(out, "{text}:\n{href}"),
            Part::Heading { text, href: Some(href) } => writeln!(out, "{text}\n{href}"),
            Part::Heading { text, href: None } => writeln!(out, "{text}"),
            Part::Change(change) => written(&mut out, change),
            Part::Facts(rows) => {
                rows.iter().try_for_each(|(name, value)| writeln!(out, "{name}: {value}"))
            }
        };
    }
    if let Some(reason) = &letter.reason {
        let _ = write!(out, "\n{reason}\n");
    }
    if let Some(stop) = &letter.stop {
        let _ = writeln!(out, "Dejar de recibir estos correos: {stop}");
    }
    out
}
