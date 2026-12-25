//! What the State buys, what is grown and who looks after tourists in a department. One question
//! at a time, for one or two departments, beside the year before and with what the source
//! cannot say.

mod answer;

use serde::Deserialize;
use traza_kit::{Result, Str, choice, text::together, unchecked};
use traza_web::{
    Caller, Html, Out, Page, Query, Routes, html, options,
    ui::{self, Choice, Item, Origin},
};

use super::{chosen, origins, page};
use crate::{
    address, anomalies,
    dane::{GDP, POPULATION, POVERTY},
    places::{self, Place},
    recipes::{Recipe, YEARS, recipe},
};
use answer::Question;

const PATH: &str = "/markets/sectores";

pub(super) fn routes() -> Routes {
    Routes::new().page(PATH, sectors)
}

choice! {
    /// What can be asked about a department.
    pub enum Topic {
        Methods = "compras" => "Cómo compra el Estado",
        Buyers = "entidades" => "Qué sectores del Estado compran",
        Contracts = "contratos" => "Qué tipo de contratos firma el Estado",
        Crops = "cultivos" => "Qué se cultiva",
        Tourism = "turismo" => "Quién atiende turistas",
    }
}

impl Topic {
    const fn id(self) -> &'static str {
        match self {
            Self::Methods => "procurement-methods",
            Self::Buyers => "procurement-sectors",
            Self::Contracts => "public-contracts",
            Self::Crops => "crop-supply",
            Self::Tourism => "tourism-register",
        }
    }

    pub fn of(recipe: &Recipe) -> Option<Self> {
        Self::ALL.iter().copied().find(|topic| topic.id() == recipe.id)
    }

    const fn summary(self) -> &'static str {
        match self {
            Self::Methods => {
                "Cuántos contratos se firman por licitación, mínima cuantía, contratación directa y otras formas."
            }
            Self::Buyers => {
                "Qué parte del Estado firma más contratos, como salud, educación o vivienda."
            }
            Self::Contracts => {
                "Cuántos contratos son de servicios, suministros, obras o arriendos."
            }
            Self::Crops => "Toneladas, hectáreas y rendimiento de cada cultivo.",
            Self::Tourism => {
                "Hoteles, agencias, guías y otros prestadores en el registro nacional de turismo."
            }
        }
    }

    /// What the figures count, of whom and when.
    fn meaning(self, year: i32) -> String {
        let contracts = format!(
            "Contratos que firmaron en {year} las entidades públicas del departamento, según \
             SECOP II. Cuenta dónde está la entidad, no dónde se hace el trabajo."
        );
        match self {
            Self::Methods => contracts,
            Self::Contracts => contracts,
            Self::Buyers => {
                format!("{contracts} El sector es el de la entidad, no el de lo que compra.")
            }
            Self::Crops => format!(
                "Toneladas que los municipios reportaron en las Evaluaciones Agropecuarias \
                 Municipales de {year}. En los cultivos de ciclo corto cuenta lo que se cosechó \
                 en el año.{}",
                if year >= 2024 { " La fuente todavía puede corregirlas." } else { "" }
            ),
            Self::Tourism => format!(
                "Prestadores que entraron al registro nacional de turismo en {year}, con el \
                 estado que tenían cuando se leyó."
            ),
        }
    }

    /// What a person could take these figures for, and where the answer may be.
    fn silent(self) -> Html {
        match self {
            Self::Methods | Self::Buyers | Self::Contracts => html! {
                li { "Cuánto se compra de un producto o servicio. " a href="/customers" { "Busca compradores de lo que vendes" } }
                li { "Qué licitaciones están abiertas ni qué tan probable es ganar una." }
                li { "Qué entidad concentra las compras ni cuánto se ha pagado de cada contrato." }
                li { "Lo que se compra por fuera de SECOP II." }
            },
            Self::Crops => html! {
                li { "Quién compra la cosecha, a qué precio ni con qué ganancia. "
                    a href="/markets/colombia" { "Mira los precios mayoristas del país" } }
                li { "Cuánto cuesta llevarla a cada mercado." }
                li { "Un total de todos los cultivos. No se suman, porque unos se pesan frescos y otros secos." }
            },
            Self::Tourism => html! {
                li { "Cuántos turistas llegan, cuánto gastan ni qué tan llenos están los hoteles. "
                    a href="/markets/consumo?familia=EGIT" { "Mira cómo viajan los hogares" } }
                li { "Cuántos prestadores siguen abiertos hoy." }
                li { "Si el sector crece. Cada año agrupa registros distintos, por eso no se comparan." }
            },
        }
    }

    pub fn title(self, places: &[&Place], year: i32) -> String {
        let names: Vec<String> = places.iter().map(|place| place.short().to_owned()).collect();
        format!("{} en {}, {year}", self.label(), together(&names, "y"))
    }

    /// The address of a complete question.
    pub fn href(self, place: &Place, year: i32) -> String {
        let year = year.to_string();
        address(PATH, &[("tema", self.as_str()), ("departamento", place.code), ("anio", &year)])
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Wanted {
    tema: Option<Topic>,
    departamento: Option<String>,
    otro: Option<String>,
    anio: Option<i32>,
    #[serde(default)]
    grupo: Str<0, 120>,
}
unchecked!(Wanted);

async fn sectors(caller: Caller, Query(q): Query<Wanted>) -> Out<Page> {
    caller.require("geography:read")?;
    let place = |code: &Option<String>| -> Result<Option<&'static Place>> {
        code.as_deref().map(|code| Ok(chosen(code)?.department())).transpose()
    };
    let first = place(&q.departamento)?;
    let other = place(&q.otro)?.filter(|other| first.is_none_or(|first| first.code != other.code));
    let year = q.anio.unwrap_or(YEARS[YEARS.len() - 1]);
    let question = q.tema.zip(first).and_then(|(topic, first)| {
        Some(Question {
            topic,
            recipe: recipe(topic.id())?,
            places: std::iter::once(first).chain(other).collect(),
            year,
            typed: q.grupo.clone(),
        })
    });
    let answer = match &question {
        Some(question) => question.answer(&caller).await?,
        None => start(first, q.tema),
    };
    let reviews = caller.can(anomalies::PERMISSION);
    Ok(page("Compras públicas, cultivos y turismo")
        .lead(
            "Elige una pregunta y un departamento. Traza cuenta las filas de la fuente oficial y \
             las pone junto a las del año anterior.",
        )
        .actions(html! {
            @if reviews { (ui::btn("/markets/revision", "Datos por revisar")) }
        })
        .origins(question.map(|question| sources(question.topic)).unwrap_or_default())
        .body(html! {
            (form(&q, first, other, year))
            div id="respuesta" { (answer) }
        }))
}

/// Where the figures of a question come from, and those that say how big the place is.
fn sources(topic: Topic) -> Vec<Origin> {
    let (id, name) = match topic {
        Topic::Methods | Topic::Buyers | Topic::Contracts => {
            ("jbjy-vk9h", "SECOP II, contratos electrónicos")
        }
        Topic::Crops => ("uejq-wxrr", "Evaluaciones Agropecuarias Municipales"),
        Topic::Tourism => ("thwd-ivmp", "Registro nacional de turismo"),
    };
    let table = Origin::new(name).href(format!("https://www.datos.gov.co/d/{id}"));
    std::iter::once(table).chain(origins(&[GDP, POPULATION, POVERTY])).collect()
}

fn form(q: &Wanted, first: Option<&Place>, other: Option<&Place>, year: i32) -> Html {
    let departments =
        || places::departments().map(|place| Choice::new(place.code, place.short())).collect();
    let years = YEARS.iter().rev().map(|year| Choice::new(year.to_string(), year.to_string()));
    ui::swap_form(
        PATH,
        "#respuesta",
        html! {
            div.filters style="grid-template-columns:repeat(auto-fill,minmax(min(100%,10.5rem),1fr))" {
                div.wide {
                    (ui::select("tema", "Qué quieres saber", options!(Topic)).sometimes()
                        .placeholder("Elige una pregunta").maybe(q.tema))
                }
                (ui::select("departamento", "Departamento", departments()).sometimes()
                    .placeholder("Elige uno").maybe(first.map(|place| place.code)))
                (ui::select("otro", "Comparar con", departments()).sometimes()
                    .placeholder("Con ninguno").maybe(other.map(|place| place.code)))
                (ui::select("anio", "Año", years.collect()).value(year))
                (ui::search("grupo", "Solo los que digan").value(&q.grupo).max(120)
                    .placeholder("café, salud, hotel"))
                noscript { button.btn type="submit" { "Ver" } }
            }
        },
    )
}

/// What to do until there is a complete question.
fn start(place: Option<&Place>, topic: Option<Topic>) -> Html {
    if topic.is_some() {
        return ui::empty(
            "Elige un departamento",
            "La fuente se consulta para un departamento a la vez. Puedes comparar dos.",
            html! {},
        );
    }
    let link = |topic: &Topic| {
        let mut pairs = vec![("tema", topic.as_str())];
        pairs.extend(place.map(|place| ("departamento", place.code)));
        Item::new(address(PATH, &pairs), topic.label()).body(topic.summary())
    };
    html! {
        section { h2 { "Elige una pregunta" } (ui::items(Topic::ALL.iter().map(link))) }
    }
}
