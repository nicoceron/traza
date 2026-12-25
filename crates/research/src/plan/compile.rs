//! Turns what somebody wants to know into steps. Everything that no step answers stays in the
//! plan with its reason, so nobody takes a gap for an answer.

use std::collections::{BTreeMap, BTreeSet};

use serde_json::{Value, json};
use traza_cases::buyer::{Industry, Phase};
use traza_kit::{Check, Error, Result, canon};
use traza_territory::{
    answers::{self, Buyer, Cell, Evidence, Status},
    recipes,
};

use super::{
    Budget, Disposition, Input, MAX_ROWS, MAX_STEPS, PLANNER, Preview, Step, Unsupported,
    titles::{self, sector_question, sector_title, shown},
};
use crate::{
    capability::{self, Capability, Context, Want},
    topic,
};

type Topics = BTreeSet<String>;

/// What is wanted and the topics that ask for it, in the order of the plan.
#[derive(Default)]
struct Wanted(Vec<(usize, Want, Topics)>);

impl Wanted {
    /// `rank` is lower the more directly the question asks for it.
    fn add(&mut self, rank: usize, want: Want, topic: &str) {
        match self.0.iter_mut().find(|(_, known, _)| *known == want) {
            Some((old, _, topics)) => {
                *old = rank.min(*old);
                topics.insert(topic.into());
            }
            None => self.0.push((rank, want, BTreeSet::from([topic.into()]))),
        }
    }

    fn topics(&self, want: Want) -> Option<&Topics> {
        self.0.iter().find(|(_, known, _)| *known == want).map(|(.., topics)| topics)
    }

    /// What was asked for in so many words goes first, and knowing who the company is before
    /// everything else. A plan that does not fit leaves out what comes last.
    fn sorted(mut self) -> Self {
        let place = |want| match want {
            Want::Directory => 0,
            Want::Screening => 1,
            _ => 2,
        };
        self.0.sort_by_key(|(rank, want, _)| (*rank, place(*want)));
        self
    }
}

pub fn compile(input: &Input, context: &Context) -> Result<Preview> {
    input.check()?;
    if input.departments().any(|code| !context.departments.contains_key(code)) {
        return Err(Error::invalid(
            "INVESTIGATION_DEPARTMENT_UNAVAILABLE",
            "Ese departamento no existe.",
        )
        .on("department"));
    }
    let mut left = Vec::new();
    let mut topics = Vec::new();
    let mut wanted = Wanted::default();
    // Somebody who asks about one company is not asking about a sector, unless they chose a place.
    let sectors = input.subject().is_none() || input.department.is_some();
    for (topic, found) in topic::of(&input.question) {
        let wants = topic.wants.iter().filter(|want| sectors || want.recipe().is_none());
        for (rank, want) in wants.enumerate() {
            wanted.add(rank, *want, topic.id);
        }
        if !topic.reason.is_empty() {
            left.push(Unsupported {
                item_id: format!("topic-{}", topic.id),
                topic_id: topic.id.into(),
                label: topic.label.into(),
                matched_text: found.matched_text.clone(),
                disposition: Disposition::Unanswerable,
                reason: topic.reason.into(),
            });
        }
        topics.push(found);
    }
    for want in &input.requested_capabilities {
        wanted.add(0, *want, "user_selected");
    }
    let checked = wanted.topics(Want::Screening).is_some();
    // Whoever names a company wants to know which one it is. That is not asking to check it.
    // Contracts are found by number, so a name has to lead to one first.
    let by_name = input.subject_nit.is_none() && wanted.topics(Want::Purchases).is_some();
    if input.subject().is_some() && (!checked || by_name) {
        wanted.add(0, Want::Directory, "explicit_subject");
    }
    let named = input.population.is_some()
        || input.buyer_channel.is_some()
        || input.buyer_industry.is_some();
    let scope = named
        .then(|| {
            answers::scope(input.population, input.buyer_channel, input.buyer_industry.as_ref())
        })
        .transpose()?;
    if let Some(scope) = &scope {
        topics.extend(sector_of(input, scope, &mut wanted));
    }
    if wanted.0.is_empty() && left.is_empty() {
        left.push(unrecognized());
    }
    let cells = scope.as_ref().map_or(&[][..], |scope| &scope.cells);
    let wanted = wanted.sorted();
    let mut planner = Planner { input, context, wanted: &wanted, steps: Vec::new(), left };
    for (_, want, topics) in &wanted.0 {
        planner.want(*want, topics, cells);
    }
    let steps = planner.settle()?;
    seal(input, context, topics, steps, planner.left, scope.map(|scope| json!(scope)))
}

fn unrecognized() -> Unsupported {
    Unsupported {
        item_id: "topic-unrecognized".into(),
        topic_id: "unrecognized".into(),
        label: "No reconocí el tema".into(),
        matched_text: String::new(),
        disposition: Disposition::Unanswerable,
        reason:
            "Escribe una empresa, un departamento o un producto, o elige qué quieres consultar."
                .into(),
    }
}

/// The sector of the declared activity, when somebody reviewed that it has a source.
fn sector_of(input: &Input, scope: &answers::Scope, wanted: &mut Wanted) -> Option<topic::Match> {
    let Some(Industry::Declared { code, .. }) = &input.buyer_industry else { return None };
    let packs = &scope.industry.as_ref()?.selected_packs;
    let sells_to_companies = matches!(scope.buyer_channel, None | Some(Buyer::Companies));
    if packs.is_empty() || !sells_to_companies {
        return None;
    }
    for want in packs.iter().filter_map(|pack| Want::of_recipe(pack)) {
        wanted.add(0, want, "buyer_industry");
    }
    Some(topic::Match {
        topic_id: "buyer_industry".into(),
        label: "El sector de esa actividad".into(),
        matched_text: format!("CIIU {code}"),
    })
}

fn seal(
    input: &Input,
    context: &Context,
    topics: Vec<topic::Match>,
    steps: Vec<Step>,
    unsupported: Vec<Unsupported>,
    answerability: Option<Value>,
) -> Result<Preview> {
    let sum = |each: fn(&Step) -> i64| steps.iter().map(each).sum();
    let budget = Budget {
        steps: steps.len(),
        max_rows: steps.iter().map(|step| step.limits.max_rows).sum(),
        max_bytes: sum(|step| step.limits.max_bytes),
        max_duration_seconds: sum(|step| step.limits.timeout_seconds),
        max_source_calls: sum(|step| step.limits.max_source_calls),
        cost_units: sum(|step| step.limits.cost_units),
        max_attempts_per_step: crate::run::ATTEMPTS,
        provider_cost: "no_paid_provider_authorized".into(),
    };
    // Only the names this plan uses are part of it.
    let departments = context.departments.iter();
    let used: Vec<&str> = input.departments().collect();
    let context = Context {
        available: context.available.clone(),
        departments: departments
            .filter(|(code, _)| used.contains(&code.as_str()))
            .map(|(code, name)| (code.clone(), name.clone()))
            .collect(),
    };
    let preview = Preview {
        planner_version: PLANNER.into(),
        capability_version: capability::VERSION.into(),
        input: input.clone(),
        context,
        topics,
        executable: !steps.is_empty(),
        steps,
        unsupported,
        budget,
        answerability,
        preview_sha256: String::new(),
    };
    let (sealed, _) = canon::seal(serde_json::to_value(preview)?, "preview_sha256");
    Ok(serde_json::from_value(sealed)?)
}

struct Planner<'a> {
    input: &'a Input,
    context: &'a Context,
    wanted: &'a Wanted,
    steps: Vec<Step>,
    left: Vec<Unsupported>,
}

/// The kind of evidence each thing gives about a market. The others say nothing about one.
const fn evidence(want: Want) -> Option<Evidence> {
    match want {
        Want::Purchases | Want::Methods | Want::Sectors | Want::Contracts => {
            Some(Evidence::Purchases)
        }
        Want::Crops | Want::Tourism => Some(Evidence::Activity),
        Want::Survey => Some(Evidence::Incidence),
        Want::Directory | Want::Screening | Want::Comparison => None,
    }
}

impl Planner<'_> {
    fn want(&mut self, want: Want, topics: &Topics, cells: &[Cell]) {
        let cell = evidence(want)
            .and_then(|evidence| cells.iter().find(|cell| cell.evidence_class == evidence));
        let refused =
            cell.filter(|cell| matches!(cell.status, Status::NotApplicable | Status::Prohibited));
        if let Some(cell) = refused {
            let reason = cell.statement.clone();
            return self.leave("channel", want, topics, Disposition::Buyer, &reason);
        }
        if !self.context.can(want.capability()) {
            let reason =
                "Esa fuente está cerrada ahora en esta instalación. Traza no la cambia por otra.";
            return self.leave("unavailable", want, topics, Disposition::Closed, reason);
        }
        let missing = match want {
            Want::Directory => self.directory(topics),
            Want::Screening => self.screening(topics),
            Want::Purchases => self.purchases(topics),
            Want::Survey => self.survey(topics),
            Want::Comparison => self.comparison(),
            Want::Methods | Want::Sectors | Want::Contracts | Want::Crops | Want::Tourism => {
                self.sector(want, topics)
            }
        };
        if let Err(reason) = missing {
            self.leave("scope", want, topics, Disposition::Missing, reason);
        }
    }

    fn leave(
        &mut self,
        prefix: &str,
        want: Want,
        topics: &Topics,
        disposition: Disposition,
        reason: &str,
    ) {
        self.left.push(Unsupported {
            item_id: format!("{prefix}-{}", want.as_str().replace(':', "-")),
            topic_id: topics.first().cloned().unwrap_or_default(),
            label: want.label().into(),
            matched_text: String::new(),
            disposition,
            reason: reason.into(),
        });
    }

    fn step(
        &mut self,
        id: impl Into<String>,
        capability: Capability,
        topics: &Topics,
        (title, question): (String, String),
        parameters: Value,
    ) -> &mut Step {
        let parameters = match parameters {
            Value::Object(parameters) => parameters.into_iter().collect(),
            _ => BTreeMap::new(),
        };
        self.steps.push(Step {
            step_id: id.into(),
            ordinal: self.steps.len() + 1,
            capability_id: capability,
            capability_version: capability::VERSION.into(),
            title,
            subquestion: question,
            parameters,
            depends_on: Vec::new(),
            topic_ids: topics.iter().cloned().collect(),
            source_ids: capability.sources(),
            limits: capability.limits(),
            limitations: capability.limitations().iter().map(ToString::to_string).collect(),
        });
        let last = self.steps.len() - 1;
        &mut self.steps[last]
    }

    fn directory(&mut self, topics: &Topics) -> Result<(), &'static str> {
        let subject = self
            .input
            .subject_nit
            .as_deref()
            .or(self.input.subject_name.as_deref())
            .ok_or("Escribe el nombre o el NIT de la empresa. Traza no la adivina.")?
            .to_owned();
        let words = (
            format!("«{}» en los directorios públicos", shown(&subject)),
            "¿Qué empresas aparecen con ese nombre o ese NIT?".to_owned(),
        );
        let parameters = json!({"query": subject, "limit": 20});
        self.step("directory", Capability::Directory, topics, words, parameters);
        Ok(())
    }

    fn screening(&mut self, topics: &Topics) -> Result<(), &'static str> {
        let subject =
            self.input.subject().ok_or("Escribe el nombre o el NIT de la empresa que revisas.")?;
        let words = (
            format!("«{}» en las listas de sanciones y multas", shown(subject)),
            "¿Aparece en alguna lista oficial de sanciones o multas?".to_owned(),
        );
        let parameters = json!({"name": self.input.subject_name, "nit": self.input.subject_nit});
        self.step("screening", Capability::Screening, topics, words, parameters);
        Ok(())
    }

    /// Two different questions: what the State buys, and what it bought from one company.
    fn purchases(&mut self, topics: &Topics) -> Result<(), &'static str> {
        let (input, year) = (self.input, self.input.year);
        if let Some(nit) = input.subject_nit.as_deref() {
            let words = (
                format!("Contratos de la empresa con el Estado en {year}"),
                format!("¿Qué contratos firmó con entidades públicas en {year}?"),
            );
            let parameters = json!({"stage": Phase::Contracts, "supplier": nit, "year": year});
            self.step("procurement-supplier", Capability::Purchases, topics, words, parameters)
                .source_ids = table(Phase::Contracts.dataset());
        }
        let Some(term) = input.procurement_term.as_deref() else {
            return match (&input.subject_nit, &input.subject_name) {
                (Some(_), _) => Ok(()),
                (None, Some(_)) => Err(
                    "Para ver sus contratos falta el NIT. Escríbelo, o empieza y escoge la empresa entre las que salgan.",
                ),
                (None, None) => {
                    Err("Escribe qué producto o servicio buscas, por ejemplo papelería.")
                }
            };
        };
        if input.procurement_stages.is_empty() {
            return Err("Elige si quieres ver planes de compra, procesos o contratos.");
        }
        for stage in Phase::ALL.iter().filter(|stage| input.procurement_stages.contains(stage)) {
            // The table of purchase plans does not say where the buyer is.
            let place = input.department.as_deref().filter(|_| *stage != Phase::Plans);
            let name = place.and_then(|code| self.context.departments.get(code)).cloned();
            let at = name.as_ref().map(|name| format!(" en {name}")).unwrap_or_default();
            let words = titles::purchases(*stage, term, year, &at);
            let parameters = json!({
                "stage": stage,
                "term": term,
                "year": year,
                "department": place,
                "department_name": name,
                "limit": 50,
            });
            let id = format!("procurement-{stage}");
            self.step(id, Capability::Purchases, topics, words, parameters).source_ids =
                table(stage.dataset());
        }
        Ok(())
    }

    fn sector(&mut self, want: Want, topics: &Topics) -> Result<(), &'static str> {
        let Some(recipe) = want.recipe().and_then(recipes::recipe) else { return Ok(()) };
        let year = self.input.year;
        let codes: Vec<String> = self.input.departments().map(str::to_owned).collect();
        if codes.is_empty() {
            return Err("Elige un departamento.");
        }
        for code in &codes {
            let name = &self.context.departments[code];
            let words = (sector_title(want, name), sector_question(want, name, year));
            let parameters = json!({"recipe_id": recipe.id, "department": code, "year": year});
            let id = format!("decision-{}-{code}", recipe.id);
            self.step(id, Capability::Sector, topics, words, parameters).source_ids =
                table(recipe.dataset);
        }
        let compared = self.wanted.topics(Want::Comparison);
        if let ([left, right], Some(topics)) = (codes.as_slice(), compared) {
            self.side_by_side(want, topics, [left, right]);
        }
        Ok(())
    }

    /// Comes right after the two steps it needs, so a plan that is cut never loses only this.
    fn side_by_side(&mut self, want: Want, topics: &Topics, codes: [&String; 2]) {
        let recipe = want.recipe().unwrap_or_default();
        let [from, to] = codes.map(|code| &self.context.departments[code]);
        let title = sector_title(want, &format!("{from} y {to}"));
        let question = format!("¿En qué se diferencian {from} y {to}?");
        let parameters = json!({
            "recipe_id": recipe,
            "left": codes[0],
            "right": codes[1],
            "year": self.input.year,
        });
        let id = format!("comparison-{recipe}");
        let words = (format!("{title}, lado a lado"), question);
        let step = self.step(id, Capability::Comparison, topics, words, parameters);
        step.depends_on = codes.map(|code| format!("decision-{recipe}-{code}")).to_vec();
    }

    fn survey(&mut self, topics: &Topics) -> Result<(), &'static str> {
        let words = (
            "Internet e inteligencia artificial en el país".to_owned(),
            "¿Cuántos hogares tienen internet y para qué usa la gente la inteligencia artificial?"
                .to_owned(),
        );
        let parameters = json!({"brief_id": "digital-access-ai-use/1"});
        self.step("survey-digital-access", Capability::Survey, topics, words, parameters);
        Ok(())
    }

    /// The steps come with the sectors. This only says what they lack.
    fn comparison(&self) -> Result<(), &'static str> {
        if self.input.comparator_department.is_none() {
            return Err("Elige dos departamentos distintos.");
        }
        if !self.wanted.0.iter().any(|(_, want, _)| want.recipe().is_some()) {
            return Err(
                "Di qué quieres comparar, por ejemplo las cosechas o la forma de contratar.",
            );
        }
        Ok(())
    }

    /// The steps that stay: without the ones somebody took out, without the ones that needed
    /// those, and no more than what fits.
    fn settle(&mut self) -> Result<Vec<Step>> {
        let excluded: BTreeSet<&str> =
            self.input.excluded_steps.iter().map(|id| id.as_str()).collect();
        if excluded.iter().any(|id| !self.steps.iter().any(|step| step.step_id == *id)) {
            return Err(Error::invalid(
                "INVESTIGATION_EXCLUSION_UNKNOWN",
                "Quitaste un paso que ya no está en el plan.",
            ));
        }
        let mut kept: Vec<Step> = Vec::new();
        for mut step in std::mem::take(&mut self.steps) {
            let has = |id: &String| kept.iter().any(|step| step.step_id == *id);
            let rows: usize = kept.iter().map(|step| step.limits.max_rows).sum();
            let (prefix, disposition, reason) = if excluded.contains(step.step_id.as_str()) {
                ("excluded", Disposition::Excluded, "Lo quitaste del plan.")
            } else if !step.depends_on.iter().all(has) {
                let removed = step.depends_on.iter().any(|id| excluded.contains(id.as_str()));
                let why = if removed { Disposition::Excluded } else { Disposition::Full };
                ("dependency", why, "Necesita otro paso que no quedó en el plan.")
            } else if kept.len() >= MAX_STEPS || rows + step.limits.max_rows > MAX_ROWS {
                (
                    "budget",
                    Disposition::Full,
                    "Una investigación tiene hasta 8 pasos y 400 resultados. Haz otra con lo que falta.",
                )
            } else {
                step.ordinal = kept.len() + 1;
                kept.push(step);
                continue;
            };
            self.left.push(Unsupported {
                item_id: format!("{prefix}-{}", step.step_id),
                topic_id: step.topic_ids.first().cloned().unwrap_or_default(),
                label: step.title,
                matched_text: String::new(),
                disposition,
                reason: reason.into(),
            });
        }
        Ok(kept)
    }
}

fn table(dataset: &str) -> Vec<String> {
    vec![format!("socrata:{dataset}")]
}
