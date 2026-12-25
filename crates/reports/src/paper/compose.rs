//! What the document says, part by part, from the answer to the fine print.

use std::borrow::Cow;

use chrono::NaiveDate;
use serde_json::Value;
use traza_cases::{
    ui::words,
    work::{
        Alternatives, Decision, Disposition, Execution, Outcome, Review, ReviewCheck, Task,
        TaskStatus,
    },
};
use traza_db::Names;
use traza_kit::{Result, fmt, time};
use traza_web::{
    Html, html,
    ui::{self, Line, Mark, cell},
};

use super::{Contents, Frame, Paper, Part, evidence, kinds, lines, prose};
use crate::issued::{COVERED, Input, fields};

/// Writes the document of a report, or of what a case would say if it were issued now.
pub fn compose(input: &Input, frame: &Frame) -> Result<Paper> {
    let covered = input.template_code == COVERED;
    let contents = Contents::of(&fields::of(input)?);
    let sheet = Writer { input, frame, contents: &contents, covered };
    let title = if covered { "Extracto de un informe" } else { sheet.title() };
    Ok(Paper {
        issuer: frame.workspace.into(),
        kind: if covered { "Copia con partes cubiertas" } else { kinds::name(&contents) },
        edition: sheet.edition(),
        title: title.into(),
        parts: sheet.parts(),
    })
}

pub(super) struct Writer<'a> {
    pub input: &'a Input,
    pub frame: &'a Frame<'a>,
    pub contents: &'a Contents,
    pub covered: bool,
}

fn part(name: &'static str, body: Html) -> Option<Part> {
    Some(Part { name, body })
}

impl Writer<'_> {
    fn title(&self) -> &str {
        self.input.binding("title").unwrap_or("Informe")
    }

    fn edition(&self) -> String {
        let version = format!("Versión {}", self.input.revision());
        match self.frame.issued {
            Some((at, _)) => format!("{version}, emitido el {}", time::date(at.local_date())),
            None => format!("{version}, sin emitir"),
        }
    }

    /// Day the document speaks from: the issue date, or today in a preview.
    pub fn day(&self) -> NaiveDate {
        self.frame.issued.map_or_else(time::today, |(at, _)| at.local_date())
    }

    pub fn person(&self, id: &str) -> String {
        self.frame.names.of(id).to_owned()
    }

    fn parts(&self) -> Vec<Part> {
        let said = [
            self.warning(),
            self.question(),
            self.answer(),
            self.discarded(),
            self.missing(),
            self.scope(),
            self.checks(),
            kinds::deal(self),
            kinds::suppliers(self),
            kinds::assessments(self),
            kinds::relations(self),
            kinds::renewals(self),
            evidence::part(self),
            self.tasks(),
            self.notes(),
            self.other(),
        ];
        let mut parts: Vec<Part> = said.into_iter().flatten().collect();
        let reading = self.reading(&parts);
        parts.extend(reading);
        parts.extend(self.proof());
        parts
    }

    /// How many parts of the original are not here.
    fn hidden(&self) -> i64 {
        self.input.generated_for.get("omitted_fields").and_then(Value::as_i64).unwrap_or_default()
    }

    /// A covered copy says so before anything else.
    fn warning(&self) -> Option<Part> {
        if !self.covered {
            return None;
        }
        let body = html! {
            p { strong {
                @match self.hidden() {
                    0 => "Esta copia trae todas las partes del informe original.",
                    1 => "A esta copia se le cubrió una parte del informe original.",
                    many => { "A esta copia se le cubrieron " (fmt::int(many)) " partes del informe original." }
                }
            } }
            p { "No dice cuáles son. Lo que no aparece aquí puede existir en el original, así que no saques conclusiones de su ausencia." }
        };
        part("Antes de leer", body)
    }

    fn question(&self) -> Option<Part> {
        part("Pregunta", html! { p.ask { (lines(self.contents.scope("question")?)) } })
    }

    fn answer(&self) -> Option<Part> {
        let decision = self.contents.decision.as_ref()?;
        let lapsed = decision.lapsed(self.day());
        let pending = decision.disposition == Disposition::Pending;
        let decided = self.input.reviewer.as_deref().filter(|_| !pending);
        let when = self.input.binding("decision_at").and_then(traza_kit::At::parse);
        let mut facts = Vec::new();
        if !decision.conditions.is_empty() {
            facts.push(("Condiciones", lines(&decision.conditions)));
        }
        if let Some(end) = decision.expires_on {
            facts.push((
                if lapsed { "Venció" } else { "Vigente hasta" },
                html! { (time::date(end)) },
            ));
        }
        if let Some(id) = decided {
            facts.push(("Decidió", html! {
                (self.person(id)) @if let Some(at) = when { ", el " (time::date(at.local_date())) }
            }));
        }
        if let Some(owner) = &self.contents.owner {
            facts.push(("Responde por el caso", html! { (self.person(owner)) }));
        }
        part(
            "Respuesta",
            html! {
                p.answer { (verdict(decision, lapsed)) }
                @if pending { p { "El caso todavía no tiene una decisión registrada." } }
                @if lapsed { p { "La aprobación ya no vale. Terminó en la fecha que se le puso." } }
                (prose(&decision.rationale))
                @if !facts.is_empty() { (ui::facts_lines(facts)) }
            },
        )
    }

    fn discarded(&self) -> Option<Part> {
        let body = match &self.contents.decision.as_ref()?.alternatives {
            Alternatives::Text(text) if !text.is_empty() => prose(text),
            Alternatives::Listed(items) if !items.is_empty() => html! {
                (ui::table(["Opción", "Por qué se consideró", "Por qué no"]).rows(items.iter().map(|item| {
                    vec![cell(html! { strong { (item.option) } }), cell(lines(&item.rationale)), cell(lines(&item.rejected_reason))]
                })))
            },
            _ => return None,
        };
        part("Opciones descartadas", body)
    }

    /// Open questions, right after the answer that has to live with them.
    fn missing(&self) -> Option<Part> {
        let contents = self.contents;
        // What was covered may hold open questions too, so their absence says nothing.
        let whole = contents.checks.is_some() && contents.tasks.is_some() && self.hidden() == 0;
        let mut open: Vec<Html> = Vec::new();
        for check in contents.checks.iter().flatten() {
            if let Some(why) = unresolved(check, self.day()) {
                open.push(html! { strong { (check.label) } ". " (why) });
            }
        }
        for item in contents.evidence.iter().filter(|item| !item.complete) {
            open.push(html! { strong { (item.title()) } ". La fuente respondió solo una parte." });
        }
        for item in contents.suppliers.iter().flat_map(|list| list.candidates.iter()) {
            if !item.unknowns.is_empty() {
                let name = contents.named(&item.evidence_id, "Un proveedor");
                open.push(html! { strong { (name) } ". " (lines(&item.unknowns)) });
            }
        }
        if let Some(deal) = contents.deal.as_ref().filter(|deal| !deal.missing_evidence.is_empty())
        {
            open.push(lines(&deal.missing_evidence));
        }
        for task in contents.tasks.iter().flatten().filter(|task| task.status == TaskStatus::Open) {
            open.push(html! { strong { (task.title) } ". " (charge(task, self.frame.names)) });
        }
        let none = open.is_empty();
        part(
            "Lo que falta por saber",
            html! {
                @if !none { ul { @for item in open { li { (item) } } } }
                @if !whole { p { "Este documento puede no traer todo lo que falta por saber." } }
                @else if none { p { "En el caso no hay tareas ni verificaciones abiertas. Eso solo habla de lo que se preguntó." } }
            },
        )
    }

    fn scope(&self) -> Option<Part> {
        let mut facts: Vec<(&'static str, Html)> = Vec::new();
        for (name, label) in [
            ("relationship", "Relación"),
            ("activity", "Actividad"),
            ("geography", "Dónde"),
            ("specification", "Qué se pidió"),
        ] {
            if let Some(text) = self.contents.scope(name) {
                facts.push((label, lines(text)));
            }
        }
        if let Some(country) =
            self.contents.scope("jurisdiction").filter(|text| *text != "Colombia")
        {
            facts.push(("País", html! { (country) }));
        }
        if let Some(day) = self.contents.scope("as_of") {
            facts.push(("Fecha de corte", html! { (super::words::day(day)) }));
        }
        if let Some(channel) = self.contents.scope.get("commercial_context") {
            let channel = channel
                .get("buyer_channel")
                .and_then(|code| super::words::plain("buyer_channel", code));
            facts.extend(channel.map(|text| ("A quién se le vende", html! { (text) })));
        }
        if let Some(policy) = self.contents.scope("policy_name") {
            facts.push(("Política", html! { (policy) }));
        }
        if facts.is_empty() { None } else { part("Alcance", ui::facts_lines(facts)) }
    }

    fn checks(&self) -> Option<Part> {
        let checks = self.contents.checks.as_ref().filter(|checks| !checks.is_empty())?;
        let rows = checks.iter().map(|check| {
            vec![
                cell(html! {
                    strong { (check.label) }
                    small { @if check.required { "Obligatoria" } @else { "Opcional" } ". " (check.provenance.label()) }
                }),
                cell(html! { (result(check)) small { "Identidad " (check.identity.label().to_lowercase()) } }),
                cell(words::review(check.review)),
                cell(check.valid_until.map_or_else(|| "Sin fecha".into(), time::date)),
            ]
        });
        let argued =
            checks.iter().filter(|check| !(check.rationale.is_empty() && check.receipt.is_empty()));
        part(
            "Qué se verificó",
            html! {
                (ui::table(["Verificación", "Resultado", "Revisión", "Vigente hasta"]).rows(rows))
                @for check in argued {
                    h3 { (check.label) }
                    (prose(&check.rationale))
                    @if !check.receipt.is_empty() { p.source { "Soporte. " (lines(&check.receipt)) } }
                }
            },
        )
    }

    fn tasks(&self) -> Option<Part> {
        let mut done = self.contents.tasks.iter().flatten();
        let done: Vec<&Task> =
            done.by_ref().filter(|task| task.status != TaskStatus::Open).collect();
        if done.is_empty() {
            return None;
        }
        part(
            "Tareas cerradas",
            html! {
                (ui::table(["Tarea", "Quién la tuvo", "Cómo terminó"]).rows(done.iter().map(|task| {
                    let mark = if task.status == TaskStatus::Done { Mark::Full } else { Mark::Stop };
                    vec![
                        cell(&*task.title),
                        cell(self.person(&task.owner)),
                        cell(html! { (ui::mark(mark, task.status.label())) small { (lines(&task.receipt)) } }),
                    ]
                })))
            },
        )
    }

    fn notes(&self) -> Option<Part> {
        let note = self.contents.note.as_deref().filter(|note| !note.trim().is_empty())?;
        part("Notas", prose(note))
    }

    /// Records written by an earlier version of Traza that no longer has the same shape.
    fn other(&self) -> Option<Part> {
        if self.contents.other.is_empty() {
            return None;
        }
        part(
            "Otros datos",
            html! {
                @for (label, value) in &self.contents.other {
                    h3 { (label) }
                    @match evidence::value(value, 0) { Some(drawn) => (drawn), None => p { "Sin registrar" } }
                }
            },
        )
    }

    /// What the lines used above mean, and what no report of this kind can prove.
    fn reading(&self, parts: &[Part]) -> Option<Part> {
        let drawn: String = parts.iter().map(|part| part.body.clone().into_string()).collect();
        let used = |line: &Line| drawn.contains(&format!("data-line=\"{}\"", line.code()));
        let lines = Line::LEGEND.into_iter().chain([Line::Missing]).filter(used);
        let lines: Vec<Line> = lines.collect();
        part(
            "Para leerlo bien",
            html! {
                @if !lines.is_empty() {
                    p { "Las líneas dicen qué tan seguro es cada dato." }
                    dl.facts.lines {
                        @for line in lines { div { dt { (ui::line(line)) } dd { (line.meaning()) } } }
                    }
                }
                ul { @for text in self.input.caveats.iter().skip(usize::from(!self.covered)) { li { (text) } } }
            },
        )
    }

    fn proof(&self) -> Option<Part> {
        let input = self.input;
        let mut facts = vec![(
            "Caso",
            html! { code { (input.binding("case_id").unwrap_or_default()) } small {
                "Versión " (input.revision()) ", guardada el " (time::moment(input.generated_at))
                @if !self.covered { " por " (self.person(&input.author)) }
            } },
        )];
        if let Some(original) = input.binding("parent_report_id") {
            facts.push(("Informe original", html! { code { (original) } }));
        }
        if let Some((at, by)) = self.frame.issued {
            facts.push((
                if self.covered { "Esta copia" } else { "Este informe" },
                html! {
                    code { (input.report_id) }
                    small { "Emitido el " (time::moment(at)) " por " (by) }
                },
            ));
        }
        facts.push((
            "Huella de la versión",
            html! { code { (input.binding("sha256").unwrap_or_default()) } },
        ));
        let items = &self.contents.evidence;
        part(
            "Cómo comprobarlo",
            html! {
                p { "Quien emitió este informe puede abrir en Traza el caso y la versión que dice aquí. Si la huella es la misma, el contenido no ha cambiado." }
                (ui::facts_lines(facts))
                @if !items.is_empty() {
                    (ui::table(["Evidencia", "Fuente y versión", "Huella"]).rows(items.iter().map(|item| vec![
                        cell(item.title()),
                        cell(html! { code { (short(&item.source_identity)) } small { code { (short(&item.source_revision)) } } }),
                        cell(html! { code { (evidence::seal(item)) } }),
                    ])))
                }
            },
        )
    }
}

fn verdict(decision: &Decision, lapsed: bool) -> Html {
    match decision.disposition {
        Disposition::Pending => ui::mark(Mark::Open, "Sin decidir"),
        _ if lapsed => ui::mark(Mark::Due, "Aprobación vencida"),
        given => words::disposition(given),
    }
}

/// A long identifier by its ends. The whole one is in the file with the evidence, and what
/// proves the content is its digest.
fn short(id: &str) -> Cow<'_, str> {
    const WHOLE: usize = 44;
    let letters = id.chars().count();
    if letters <= WHOLE {
        return id.into();
    }
    let (start, end) = (id.chars().take(28), id.chars().skip(letters - 8));
    start.chain(['…']).chain(end).collect::<String>().into()
}

/// Who has an open task, and until when.
pub fn charge(task: &Task, names: &Names) -> String {
    let person = names.of(&task.owner);
    task.due_date.map_or_else(
        || format!("La tiene {person}, sin fecha."),
        |day| format!("La tiene {person} para el {}.", time::date(day)),
    )
}

/// What came out of a check. When a person did it, no source answered and only they speak.
pub fn result(check: &ReviewCheck) -> Html {
    match check.review {
        Review::Accepted if check.outcome == Outcome::NotChecked => {
            ui::line_with(Line::Verified, "La confirmó una persona")
        }
        Review::RejectedMatch if check.outcome == Outcome::NotChecked => {
            ui::line_with(Line::Verified, "La descartó una persona")
        }
        _ => words::support(check),
    }
}

/// Why a check cannot be counted on yet.
fn unresolved(check: &ReviewCheck, day: NaiveDate) -> Option<String> {
    let end = check.valid_until.filter(|end| *end < day);
    let why = match (check.execution, check.outcome, check.review) {
        (_, Outcome::NotApplicable, review) if review.settled() => return None,
        (_, _, review) if review.settled() => {
            return end.map(|end| format!("Se revisó, pero dejó de valer el {}.", time::date(end)));
        }
        (Execution::Failed, ..) | (_, Outcome::Unavailable, _) => "La fuente no respondió.",
        (Execution::NotRequested, Outcome::NotChecked, _) => "Nadie la ha hecho.",
        (_, _, Review::Escalated) => "Está en manos de otra persona.",
        (_, _, Review::NeedsInformation) => "Falta información para concluir.",
        (_, Outcome::Candidate, _) => "Hay una posible coincidencia que nadie ha revisado.",
        (_, Outcome::Stale, _) => "La respuesta es vieja y hay que volver a consultar.",
        (Execution::Partial, ..) => "La fuente respondió solo una parte.",
        _ => "Tiene respuesta, pero nadie la ha revisado.",
    };
    Some(why.into())
}
