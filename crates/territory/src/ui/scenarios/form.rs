//! The form of a scenario. Every number says where it comes from, and a cost can be added or
//! taken away without losing anything that was already typed.

use traza_kit::Result;
use traza_web::{
    Html, Page, html, options,
    ui::{self, Choice},
};

use super::{
    page,
    typed::{Changed, CostRow, Typed},
    words,
};
use crate::{
    places,
    scenario::{AreaBasis, CostKind, Origin, TaxBasis, Template, Unit},
};

/// Two fields side by side, one below the other on a phone.
const PAIR: &str = "--col:12rem;gap:1rem 1.5rem";
const HALVES: &str = "display:grid;grid-template-columns:1fr 1fr;gap:1rem;align-items:end";
/// Between one number and the next.
const APART: &str = "border-top:1px solid var(--rule);padding-top:1.25rem";
/// Origins of numbers that can be checked somewhere.
const CHECKED: [&str; 3] =
    [Origin::Record.as_str(), Origin::Source.as_str(), Origin::Proxy.as_str()];
const CITED: [&str; 2] = [Origin::Source.as_str(), Origin::Proxy.as_str()];

/// The questions that change with each calculation.
struct Words {
    question: &'static str,
    /// Who or what is counted.
    group: &'static str,
    example: &'static str,
}

const fn asked(template: Template) -> Words {
    match template {
        Template::Paint => Words {
            question: "¿Cuánta pintura compramos para el bloque norte?",
            group: "Qué construcción es",
            example: "Bloque norte, 24 apartamentos",
        },
        Template::Laundry => Words {
            question: "¿Qué capacidad de lavado necesita el hotel?",
            group: "Qué hotel o qué hoteles",
            example: "Hotel del centro, categoría cuatro estrellas",
        },
        Template::DeliveredCost => Words {
            question: "¿A cuánto nos sale cada silla puesta en el colegio?",
            group: "Qué producto y para quién",
            example: "Sillas para colegios públicos",
        },
    }
}

/// The page with the form. `base` is the kept scenario being corrected.
pub fn sheet(typed: &Typed, base: Option<&str>, changed: Option<&Changed>) -> Result<Page> {
    let template = typed.template()?;
    let form = Form { typed, template, changed };
    Ok(page(template.label()).lead(template.formula()).body(html! {
        div.split {
            form.fields method="post" action="/scenarios/calcular" style="gap:2.5rem" data-guard {
                (ui::hidden("_key", traza_db::Key::random().as_str()))
                (ui::hidden("calculo", template))
                @if let Some(base) = base { (ui::hidden("base", base)) }
                // Enter calculates, although the buttons of the costs come before.
                button.sr type="submit" tabindex="-1" aria-hidden="true" { "Calcular" }
                (form.about())
                (form.numbers())
                @if template == Template::DeliveredCost { (form.costs()?) }
                (ui::submit("Calcular"))
            }
            (origins())
        }
    }))
}

/// What each origin means, beside the form.
fn origins() -> Html {
    html! {
        aside.stack.tight {
            h2 { "De dónde sale un dato" }
            (ui::facts_lines([
                (Origin::Record.label(), html! { "Una factura, una medida o un conteo que puedes mostrar." }),
                (Origin::Assumption.label(), html! { "Lo que crees mientras lo averiguas." }),
                (Origin::Source.label(), html! { "Un dato publicado sobre el mismo lugar y el mismo grupo." }),
                (Origin::Proxy.label(), html! { "Un dato publicado que se parece, pero habla de otra parte." }),
            ]))
            p.muted {
                "Con el mínimo y el máximo ves cuánto cambia el resultado si un dato no es el que crees."
            }
        }
    }
}

/// A number the form asks for.
struct Asked<'a> {
    key: &'a str,
    title: &'a str,
    hint: &'a str,
    /// The label of the control where it is typed.
    question: &'a str,
}

struct Form<'a> {
    typed: &'a Typed,
    template: Template,
    changed: Option<&'a Changed>,
}

impl Form<'_> {
    fn get(&self, name: &str) -> &str {
        self.typed.get(name)
    }

    fn about(&self) -> Html {
        let words = asked(self.template);
        let day = |name, label| ui::date(name, label).value(self.get(name));
        html! {
            section {
                h2 { "De qué se trata" }
                div.fields {
                    (ui::text("titulo", "Nombre del escenario").value(self.get("titulo")).max(200))
                    (ui::textarea("pregunta", "Qué quieres saber").value(self.get("pregunta"))
                        .max(1000).placeholder(words.question))
                    div.cols style=(PAIR) {
                        (ui::text("lugar", "Lugar").value(self.get("lugar")).max(300).suggest(cities()))
                        (ui::text("grupo", words.group).value(self.get("grupo")).max(1000)
                            .placeholder(words.example))
                    }
                    div.cols style="--col:10rem;gap:1rem 1.5rem" {
                        (day("desde", "Desde"))
                        (day("hasta", "Hasta"))
                        (day("corte", "Fecha de los datos"))
                    }
                    @match self.template {
                        Template::Paint => (self.area()),
                        Template::DeliveredCost => (self.delivery()),
                        Template::Laundry => {}
                    }
                }
            }
        }
    }

    fn area(&self) -> Html {
        html! {
            (ui::radios("medida", "Qué área conoces", &options!(AreaBasis), self.get("medida")))
            (ui::text("cuenta", "Qué parte se pinta y cuál no").value(self.get("cuenta")).max(1000)
                .placeholder("Muros y techos por dentro, sin fachada ni parqueaderos"))
        }
    }

    fn delivery(&self) -> Html {
        html! {
            div.cols style=(PAIR) {
                (ui::text("unidad", "Unidad que entregas").value(self.get("unidad")).max(80)
                    .hint("En singular, como silla, caja o kilo."))
                (ui::text("moneda", "Moneda de los costos").value(self.get("moneda")).max(3)
                    .pattern("[A-Za-z]{3}").hint("Tres letras, como COP o USD."))
            }
            (ui::text("entrega", "Dónde y cómo se entrega").value(self.get("entrega")).max(1000)
                .placeholder("Descargada en el colegio, en Cali"))
        }
    }

    fn numbers(&self) -> Html {
        html! {
            section {
                h2 { "Los números" }
                div.fields {
                    @for needed in self.template.inputs() {
                        (self.number(&Asked {
                            key: needed.key,
                            title: needed.label,
                            hint: words::hint(needed.key),
                            question: words::question(needed.unit),
                        }, &html! {}))
                    }
                }
            }
        }
    }

    /// Asks for one number, how far it could move and where it comes from.
    fn number(&self, asked: &Asked, more: &Html) -> Html {
        let Asked { key, title, hint, question } = *asked;
        let name = |part: &str| format!("{key}_{part}");
        let field = |part: &str| self.get(&name(part)).to_owned();
        let origin = Origin::parse(&field("origen")).unwrap_or(Origin::Assumption);
        let detailed = origin == Origin::Assumption && !field("detalle").is_empty();
        let new = matches!(self.changed, Some(Changed::Added(id)) if id == key);
        html! {
            fieldset.fields style=(APART) tabindex=[new.then_some("-1")] autofocus[new] {
                legend.sr { (title) }
                div {
                    p.strong aria-hidden="true" { (title) }
                    @if !hint.is_empty() { p.hint { (hint) } }
                }
                (more)
                div.cols style=(PAIR) {
                    (ui::decimal(&name("valor"), question).value(field("valor")))
                    div style=(HALVES) {
                        (ui::decimal(&name("minimo"), "Mínimo").value(field("minimo")).optional())
                        (ui::decimal(&name("maximo"), "Máximo").value(field("maximo")).optional())
                    }
                }
                div.cols style=(PAIR) {
                    (ui::select(&name("origen"), "De dónde sale", options!(Origin)).value(origin))
                    (ui::text(&name("motivo"), "Por qué este valor").value(field("motivo")).max(1000))
                }
                @if detailed {
                    (ui::hidden(&name("detalle"), 1))
                    (self.details(key))
                } @else {
                    (ui::when(&name("origen"), &CHECKED, self.details(key)))
                }
                (ui::when(&name("origen"), &CITED, html! {
                    div.cols style=(PAIR) {
                        (ui::text(&name("fuente"), "Qué fuente es").value(field("fuente")).max(1000)
                            .placeholder("DANE, Censo Económico").sometimes())
                        (ui::text(&name("version"), "De qué fecha o versión").value(field("version"))
                            .max(1000).sometimes())
                    }
                }))
                (ui::when(&name("origen"), &[Origin::Proxy.as_str()], html! {
                    div.cols style=(PAIR) {
                        (ui::text(&name("lugar"), "De qué lugar es el dato").value(field("lugar"))
                            .max(300).placeholder("El mismo").sometimes())
                        (ui::text(&name("grupo"), "De quién o de qué habla").value(field("grupo"))
                            .max(1000).placeholder("Lo mismo").sometimes())
                    }
                }))
            }
        }
    }

    /// Where a number can be checked and the days it is good for.
    fn details(&self, key: &str) -> Html {
        let name = |part: &str| format!("{key}_{part}");
        let day = |part: &str, label| {
            ui::date(&name(part), label).value(self.get(&name(part))).optional()
        };
        let dated = !self.get(&name("desde")).is_empty();
        html! {
            (ui::text(&name("revisar"), "Dónde se puede revisar").value(self.get(&name("revisar")))
                .max(1000).placeholder("Un archivo, una factura o una dirección web").sometimes())
            details open[dated] {
                summary { "Vale solo en unas fechas" }
                div.cols style={ (PAIR) ";margin-top:.75rem" } {
                    (day("desde", "Vale desde"))
                    (day("hasta", "Vale hasta"))
                }
            }
        }
    }

    fn costs(&self) -> Result<Html> {
        let rows = self.typed.costs()?;
        let focus = matches!(self.changed, Some(Changed::Removed));
        Ok(html! {
            section {
                h2 tabindex=[focus.then_some("-1")] autofocus[focus] { "Los costos" }
                p.muted { "Cada uno es el total de todas las unidades, no el de una sola." }
                div.fields {
                    @for row in &rows { (self.cost(row, &rows)) }
                    div style=(APART) {
                        p.strong { "¿Falta algún costo?" }
                        div.row {
                            @for kind in CostKind::ALL {
                                button.btn.small type="submit" name="cambio" value={ "agregar:" (kind) } formnovalidate {
                                    "Agregar " (words::inside(kind.label()))
                                }
                            }
                        }
                    }
                }
            }
        })
    }

    fn cost(&self, row: &CostRow, rows: &[CostRow]) -> Html {
        let title = title(row, rows);
        let name = |part: &str| format!("{}_{part}", row.id);
        let hint = match row.kind {
            CostKind::Product => "Lo que pagas por todas las unidades.",
            CostKind::Freight => "El transporte hasta donde se entregan.",
            CostKind::Handling => "Cargue, descargue, bodega o empaque.",
            CostKind::Tax => "Escribe el valor en dinero, no el porcentaje.",
        };
        let question = match row.kind {
            CostKind::Tax => "Cuánto es en total",
            _ => words::question(Unit::Money),
        };
        let needed = matches!(row.kind, CostKind::Product | CostKind::Freight)
            && rows.iter().filter(|other| other.kind == row.kind).count() == 1;
        let taxed = rows.iter().filter(|other| other.kind != CostKind::Tax);
        let taxed: Vec<Choice> =
            taxed.map(|other| Choice::new(&other.id, self::title(other, rows))).collect();
        let bases: Vec<&str> = self.typed.all(&name("sobre")).iter().map(String::as_str).collect();
        let more = html! {
            (ui::hidden("costo", format!("{}:{}", row.id, row.kind)))
            @if row.kind == CostKind::Tax {
                (ui::text(&name("nombre"), "Qué impuesto es").value(self.get(&name("nombre")))
                    .max(60).placeholder("IVA"))
                (ui::multi(&name("sobre"), "Sobre qué costos se cobra", &taxed, &bases))
            } @else {
                (ui::radios(&name("impuestos"), "Impuestos de este costo", &options!(TaxBasis), self.get(&name("impuestos"))))
            }
        };
        html! {
            (self.number(&Asked { key: &row.id, title: &title, hint, question }, &more))
            @if !needed {
                div.row {
                    button.btn.small type="submit" name="cambio" value={ "quitar:" (row.id) } formnovalidate {
                        "Quitar " (words::inside(&title))
                    }
                }
            }
        }
    }
}

fn title(row: &CostRow, rows: &[CostRow]) -> String {
    let alike = rows.iter().filter(|other| other.kind == row.kind).map(|other| other.id.as_str());
    words::numbered(row.kind, alike, &row.id)
}

/// Departments and their capitals, as suggestions. Any other place can be typed.
fn cities() -> Vec<String> {
    places::departments()
        .flat_map(|department| {
            let mut cities = department.municipalities();
            let capital = cities.find(|city| capital(city.code) && city.name != department.name);
            std::iter::once(department.full()).chain(capital.map(places::Place::full))
        })
        .collect()
}

/// The first code of a department is its capital, except in Cundinamarca, whose capital is
/// Bogotá.
fn capital(code: &str) -> bool {
    code.ends_with("001") && code != "25001"
}
