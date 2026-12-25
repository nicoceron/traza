//! What the State buys, what is grown and who looks after tourists in a department. One question
//! at a time, for one or two departments, beside the year before and with what the source
//! cannot say.

use serde::Deserialize;
use traza_kit::{At, Digest, Error, List, Result, Str, Text, choice, time, unchecked};
use traza_web::{
    Caller, Html, Out, Page, Query, Req, Routes, html, options,
    ui::{self, Choice, Item, Origin, Tone},
};

use super::{
    chosen, counts,
    keep::{self, Asked},
    listed, origins, page,
};
use crate::{
    address,
    anomalies::{self, Anomaly, Decision, Status},
    api::ask,
    brief::department::{Request, Selection, spelled},
    dane::{GDP, POPULATION, POVERTY},
    measures::{Indicator, dated, reading},
    places::{self, Place},
    recipes::{Answer, Delivery, Recipe, YEARS, recipe},
};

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
        format!("{} en {}, {year}", self.label(), listed(&names))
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

/// A complete question.
struct Question {
    topic: Topic,
    recipe: &'static Recipe,
    places: Vec<&'static Place>,
    year: i32,
    typed: Str<0, 120>,
}

/// Something strange in an answer, with the conclusion in force.
type Flag = (Anomaly, Option<Decision>);

/// What was read for a question: nothing is asked again after a source stops answering.
struct Readings {
    sides: Vec<counts::Side>,
    failed: Option<(&'static Place, Error)>,
    skipped: Vec<&'static Place>,
}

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
        .origins(sources())
        .body(html! {
            (form(&q, first, other, year))
            div id="respuesta" { (answer) }
        }))
}

fn sources() -> Vec<Origin> {
    let tables = [
        ("jbjy-vk9h", "SECOP II, contratos electrónicos"),
        ("uejq-wxrr", "Evaluaciones Agropecuarias Municipales"),
        ("thwd-ivmp", "Registro nacional de turismo"),
    ];
    let mut origins = origins(&[GDP, POPULATION, POVERTY]);
    let open = |(id, name)| Origin::new(name).href(format!("https://www.datos.gov.co/d/{id}"));
    origins.splice(0..0, tables.map(open));
    origins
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
                    (ui::select("tema", "Qué quieres saber", options!(Topic)).optional()
                        .placeholder("Elige una pregunta").maybe(q.tema))
                }
                (ui::select("departamento", "Departamento", departments()).optional()
                    .placeholder("Elige uno").maybe(first.map(|place| place.code)))
                (ui::select("otro", "Comparar con", departments()).optional()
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
    ui::items(Topic::ALL.iter().map(link))
}

impl Question {
    async fn answer(&self, caller: &Caller) -> Result<Html> {
        let Readings { sides, failed, skipped } = self.read(caller).await;
        let records: Vec<_> = sides.iter().map(|side| &side.answer.record).collect();
        let filter = spelled(&records, &self.typed);
        let found = sides.iter().any(|side| !side.rows(&filter).is_empty());
        let kept = if found { Some(self.kept(caller, &sides, &filter)) } else { None };
        let pair = sides.len() == 2;
        let flags = self.known(caller, &sides)?;
        let results = html! {
            @if let Some((place, error)) = &failed { (unread(place, error, &skipped)) }
            @if found { (warned(&flags, caller)) }
            @else if !sides.is_empty() { (self.nothing(&sides, &filter, &flags, caller)) }
            @if found {
                (counts::bars(self.recipe, &sides, &filter))
                @if pair {
                    @match &kept {
                        Some(Ok((_, drawing))) => (drawing),
                        _ => {},
                    }
                    // Registrations of two years are different businesses, so nothing changed.
                    @if self.topic != Topic::Tourism {
                        div {
                            @for side in &sides {
                                (ui::more(
                                    &format!("Cómo cambió {}", side.place.short()),
                                    counts::table(self.recipe, side, &filter),
                                ))
                            }
                        }
                    }
                } @else {
                    @for side in &sides { (counts::table(self.recipe, side, &filter)) }
                }
            }
            section { h3 { "Lo que estas cifras no dicen" } ul { (self.topic.silent()) } }
            (self.context())
        };
        let heading = html! {
            div.stack.tight {
                h2 { (self.topic.title(&self.places, self.year)) }
                p.muted { (self.topic.meaning(self.year)) (read_on(&sides)) }
            }
        };
        let forms = match kept {
            Some(Ok((request, _))) if keep::allowed(caller) => {
                let title = self.topic.title(&self.places, self.year);
                Some(html! { (request) (keep::forms(caller, &title)?) })
            }
            Some(Err(error)) if keep::allowed(caller) => Some(html! {
                aside { (ui::note(Tone::Warn, "Así no se puede guardar", error.message())) }
            }),
            _ => None,
        };
        Ok(match forms {
            Some(forms) => html! { div.split { div.stack { (heading) (results) } (forms) } },
            None => html! { div.stack { (heading) (results) } },
        })
    }

    async fn read(&self, caller: &Caller) -> Readings {
        let mut readings = Readings { sides: Vec::new(), failed: None, skipped: Vec::new() };
        for place in &self.places {
            if readings.failed.is_some() {
                readings.skipped.push(place);
                continue;
            }
            match ask(caller, self.recipe.id, place.code, self.year).await {
                Ok(answer) => readings.sides.push(counts::Side { place, answer }),
                Err(error) => readings.failed = Some((place, error)),
            }
        }
        readings
    }

    /// What a case would keep, with its drawing.
    fn kept(&self, caller: &Caller, sides: &[counts::Side], filter: &str) -> Result<(Html, Html)> {
        let title = self.topic.title(&self.places, self.year);
        let asked = [Asked::Departments(Request {
            kind: Default::default(),
            question: Text::clip(&title),
            title: Str::clip(title),
            period: self.year,
            group_filter: Str::clip(filter),
            selections: List::new(
                sides.iter().map(|side| self.selection(side)).collect::<Result<_>>()?,
            )
            .map_err(Error::internal)?,
        })];
        let shown = keep::read(caller, &asked)?;
        let drawing = html! { @for one in &shown { (one.drawing) } };
        Ok((keep::request(&asked)?, drawing))
    }

    fn selection(&self, side: &counts::Side) -> Result<Selection> {
        let Answer { record, retained_result_sha256, .. } = &side.answer;
        Ok(Selection {
            label: Str::clip(side.place.short()),
            recipe_id: Str::clip(self.recipe.id),
            department: Str::clip(side.place.code),
            year: self.year,
            run_id: Str::clip(&record.run_id),
            retained_result_sha256: Digest::new(retained_result_sha256.as_str())
                .map_err(Error::internal)?,
        })
    }

    /// Something strange in these answers, unless a reviewer found it was nothing.
    fn known(&self, caller: &Caller, sides: &[counts::Side]) -> Result<Vec<Flag>> {
        let target =
            |side: &counts::Side| anomalies::target(self.recipe.id, side.place.code, self.year);
        let known = caller.read(|tx| {
            sides.iter().map(|side| anomalies::about(tx, &target(side))).collect::<Result<Vec<_>>>()
        })?;
        let open = |(item, _): &Flag| !matches!(item.status, Status::Resolved | Status::Rejected);
        Ok(known.into_iter().flatten().filter(open).collect())
    }

    /// The source answered and has nothing to show.
    fn nothing(
        &self,
        sides: &[counts::Side],
        filter: &str,
        known: &[Flag],
        caller: &Caller,
    ) -> Html {
        let names: Vec<String> = sides.iter().map(|side| side.place.short().to_owned()).collect();
        let empty = sides.iter().all(|side| side.rows("").is_empty());
        let earlier = self.year - 1;
        let before = sides.iter().any(|side| !side.answer.record.empty_periods.contains(&earlier))
            && YEARS.contains(&earlier);
        ui::empty(
            &if empty {
                format!("La fuente no tiene filas de {} para {}", listed(&names), self.year)
            } else {
                format!("Ningún grupo dice «{filter}»")
            },
            html! {
                @if empty {
                    "Eso no quiere decir que no haya actividad. Puede que todavía no se haya publicado."
                    @for flag in known { (concluded(flag, caller)) }
                } @else { "Prueba con una palabra más corta o quita el filtro." }
            },
            html! {
                @if empty && before {
                    (ui::main_btn(&here("anio", Some(&earlier.to_string())), &format!("Ver {earlier}")))
                } @else if !empty {
                    (ui::main_btn(&here("grupo", None), "Quitar el filtro"))
                }
            },
        )
    }

    /// The same departments and year in other DANE figures. They help to read the answer and are
    /// never mixed with it.
    fn context(&self) -> Html {
        let year = self.year.to_string();
        let shown = ["poblacion", "pib", "pib-por-habitante", "pobreza"];
        let lines = shown.into_iter().filter_map(Indicator::get).filter_map(|indicator| {
            let table = indicator.source()?;
            let values = self.places.iter().map(|place| {
                ui::num(reading(table, place, indicator.field, &year).map(|figure| figure.text()))
            });
            let name = html! {
                div { (indicator.name) small { (dated(indicator.table, &year)) } }
            };
            Some(std::iter::once(ui::cell(name)).chain(values).collect())
        });
        let columns = std::iter::once(ui::Column::new("Dato del DANE"))
            .chain(self.places.iter().map(|place| ui::Column::num(place.short())));
        let title = match self.places.as_slice() {
            [only] => format!("Qué tan grande es {}", only.short()),
            _ => "Qué tan grande es cada lugar".into(),
        };
        html! {
            section {
                h3 { (title) }
                (ui::table(columns).rows(lines))
                p.row {
                    @for place in &self.places {
                        a href=(place.href()) { "Ver todo sobre " (place.short()) }
                    }
                }
            }
        }
    }
}

/// What to know before using the figures.
fn warned(known: &[Flag], caller: &Caller) -> Html {
    if known.is_empty() {
        return html! {};
    }
    let settled = known.iter().all(|(item, _)| item.status == Status::Accepted);
    let tone = if settled { Tone::Info } else { Tone::Review };
    let body = html! {
        @for flag in known { p { (flag.0.summary) (concluded(flag, caller)) } }
    };
    ui::note(tone, "Mira esto antes de usar las cifras", body)
}

/// What a reviewer wrote about something strange, and the way there for whoever reviews.
fn concluded((item, decision): &Flag, caller: &Caller) -> Html {
    let accepted = decision.as_ref().filter(|_| item.status == Status::Accepted);
    html! {
        @if let Some(decision) = accepted {
            " Una persona lo revisó y anotó «" (decision.reason.trim_end_matches('.')) "»."
        }
        @if caller.can(anomalies::PERMISSION) {
            " " a href={ "/markets/revision/" (item.anomaly_id) } { "Revisar este dato" }
        }
    }
}

/// The address of this page with one parameter changed.
fn here(name: &str, value: Option<&str>) -> String {
    Req::current().map_or_else(|| PATH.into(), |req| req.with_param(name, value))
}

/// When the source was read, and whether that is an old copy.
fn read_on(sides: &[counts::Side]) -> Html {
    let read = |side: &counts::Side| {
        side.answer.record.evidence.iter().filter_map(|proof| At::parse(&proof.retrieved_at)).min()
    };
    let Some(oldest) = sides.iter().filter_map(read).min() else { return html! {} };
    let stale = sides.iter().any(|side| side.answer.cache_status == Delivery::Stale);
    html! {
        " Leído el " (time::moment(oldest)) "."
        @if stale { " La fuente no respondió ahora, y esta es la última copia que hay." }
    }
}

fn unread(place: &Place, error: &Error, skipped: &[&'static Place]) -> Html {
    let title = format!("No pudimos leer las cifras de {}", place.short());
    let names: Vec<String> = skipped.iter().map(|place| place.short().to_owned()).collect();
    ui::note(
        Tone::Warn,
        &title,
        html! {
            p {
                (error.message())
                @if !names.is_empty() { " Por eso tampoco se consultó " (listed(&names)) "." }
            }
            p {
                @if error.is("LIVE_DATA_OFF") { a href="/datos" { "Encender consultas en vivo" } }
                @else { a href=(here("cursor", None)) { "Volver a intentar" } }
            }
        },
    )
}
