//! The fields of a plan. The address of the page keeps them, so a plan that nobody approved yet
//! can be sent to somebody else.

use serde::Deserialize;
use traza_cases::buyer::{Industry, Phase};
use traza_kit::{Error, Identifier, List, Result, Rule, Str, nit, unchecked};
use traza_market::companies::Asked as Company;
use traza_territory::{
    answers::{Buyer, EDITION, Population, SCHEME},
    places,
};
use traza_web::{
    Html, html, options,
    ui::{self, Choice},
};

use super::address;
use crate::{
    capability::Want,
    plan::{Input, guess, input::YEARS},
};

/// The form that the fields belong to, for the ones drawn somewhere else.
pub const FORM: &str = "datos";

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(deny_unknown_fields, default)]
pub struct Asked {
    pub pregunta: Str<0, 500>,
    empresa: Str<0, 120>,
    nit: Str<0, 40>,
    departamento: Option<String>,
    otro: Option<String>,
    anio: Option<i32>,
    termino: Str<0, 80>,
    etapa: Vec<Phase>,
    consultar: Vec<Want>,
    /// Steps that somebody took out.
    pub quitar: Vec<String>,
    poblacion: Option<Population>,
    vende: Option<Buyer>,
    ciiu: Str<0, 4>,
    /// Somebody saw the fields, so nothing is read again from the question.
    revisado: Option<u8>,
}
unchecked!(Asked);

/// The year that a question gets when it names none.
const fn latest() -> i32 {
    YEARS[YEARS.len() - 1]
}

impl Asked {
    /// The fields as they are, or with what the question names the first time.
    pub fn read(mut self) -> Self {
        if self.revisado.is_some() {
            return self;
        }
        let guess = guess::from(&self.pregunta);
        let named = guess.company.filter(|_| self.empresa.is_empty() && self.nit.is_empty());
        match named.as_deref().map(Company::parse) {
            Some(Ok(Company::Nit(base))) => self.nit = Str::clip(nit::display(&base)),
            Some(Ok(Company::Name(name))) => self.empresa = Str::clip(name),
            Some(Err(_)) | None => {}
        }
        let mut places = guess.departments.into_iter().map(str::to_owned);
        if self.departamento.is_none() {
            self.departamento = places.next();
            self.otro = self.otro.or_else(|| places.next());
        }
        self.anio = self.anio.or(guess.year);
        if self.termino.is_empty() {
            self.termino = Str::clip(guess.term.unwrap_or_default());
        }
        if self.etapa.is_empty() {
            self.etapa = guess.stages;
        }
        self.revisado = Some(1);
        self
    }

    /// Whether the address says anything, or somebody just came to change a plan.
    pub fn is_empty(&self) -> bool {
        self.revisado.is_none() && self.pregunta.is_empty()
    }

    /// The fields of an approved plan.
    pub fn of(input: &Input) -> Self {
        let owned = |code: &Option<Str<2, 2>>| code.as_deref().map(str::to_owned);
        let code = match &input.buyer_industry {
            Some(Industry::Declared { code, .. }) => code.as_str(),
            Some(Industry::Unknown {}) | None => "",
        };
        Self {
            pregunta: Str::clip(&*input.question),
            empresa: Str::clip(input.subject_name.as_deref().unwrap_or_default()),
            nit: Str::clip(input.subject_nit.as_deref().map(nit::display).unwrap_or_default()),
            departamento: owned(&input.department),
            otro: owned(&input.comparator_department),
            anio: Some(input.year),
            termino: Str::clip(input.procurement_term.as_deref().unwrap_or_default()),
            etapa: input.procurement_stages.to_vec(),
            consultar: input.requested_capabilities.to_vec(),
            quitar: input.excluded_steps.iter().map(ToString::to_string).collect(),
            poblacion: input.population,
            vende: input.buyer_channel,
            ciiu: Str::clip(code),
            revisado: Some(1),
        }
    }

    /// The same plan about one company that somebody recognised, with what it sold to the State.
    pub fn about(mut self, base: &str, name: &str) -> Self {
        self.nit = Str::clip(nit::display(base));
        self.empresa = Str::clip(name);
        if !self.consultar.contains(&Want::Purchases) {
            self.consultar.push(Want::Purchases);
        }
        self
    }

    /// What will be searched, or what is wrong with the fields.
    pub fn input(&self) -> Result<Input> {
        let question = Str::new(&*self.pregunta).map_err(|_| {
            Error::invalid(
                "INVESTIGATION_QUESTION_SHORT",
                "Escribe una pregunta de al menos ocho letras.",
            )
        })?;
        let (name, nit) = self.company()?;
        let term = Some(self.termino.trim()).filter(|term| !term.is_empty());
        let refused = |code| move |_: &str| Error::from(Rule::new(code));
        let department = |code: &Option<String>| {
            let code = code.as_deref().map(Str::new).transpose();
            code.map_err(refused("INVESTIGATION_DEPARTMENT_UNAVAILABLE"))
        };
        let industry = (!self.ciiu.is_empty()).then(|| -> Result<Industry, &str> {
            Ok(Industry::Declared {
                scheme: Str::new(SCHEME)?,
                version: Str::new(EDITION)?,
                code: Str::new(&*self.ciiu)?,
            })
        });
        let excluded = self.quitar.iter().filter_map(|id| Identifier::new(id).ok()).take(20);
        Ok(Input {
            subject_name: name
                .map(Str::new)
                .transpose()
                .map_err(refused("INVESTIGATION_SUBJECT_INVALID"))?,
            subject_nit: nit
                .map(Str::new)
                .transpose()
                .map_err(refused("INVESTIGATION_NIT_INVALID"))?,
            department: department(&self.departamento)?,
            comparator_department: department(&self.otro)?,
            procurement_term: term
                .map(Str::new)
                .transpose()
                .map_err(refused("INVESTIGATION_TERM_INVALID"))?,
            procurement_stages: List::new(self.etapa.clone())
                .map_err(refused("INVESTIGATION_STAGE_DUPLICATE"))?,
            requested_capabilities: List::new(self.consultar.clone())
                .map_err(refused("INVESTIGATION_CAPABILITY_DUPLICATE"))?,
            excluded_steps: List::new(excluded.collect())
                .map_err(refused("INVESTIGATION_EXCLUSION_DUPLICATE"))?,
            population: self.poblacion,
            buyer_channel: self.vende,
            buyer_industry: industry
                .transpose()
                .map_err(refused("INVESTIGATION_INDUSTRY_INVALID"))?,
            ..Input::new(question, self.anio.unwrap_or_else(latest))
        })
    }

    /// Name and number of the company. A number is one wherever it was written.
    fn company(&self) -> Result<(Option<String>, Option<String>)> {
        let parse = |text: &str| match text.trim() {
            "" => Ok(None),
            text => Company::parse(text).map(Some),
        };
        let (mut name, mut nit) = (None, None);
        match parse(&self.empresa)? {
            Some(Company::Name(text)) => name = Some(text),
            Some(Company::Nit(base)) => nit = Some(base),
            None => {}
        }
        match parse(&self.nit)? {
            Some(Company::Nit(base)) => nit = Some(base),
            Some(Company::Name(_)) => {
                return Err(Rule::new("INVESTIGATION_NIT_INVALID").into());
            }
            None => {}
        }
        Ok((name, nit))
    }

    /// The address of this plan with these steps left out.
    pub fn without<'a>(&self, path: &str, steps: impl Iterator<Item = &'a str>) -> String {
        let text = |value: &str| value.to_owned();
        let maybe = |value: &Option<String>| value.clone().unwrap_or_default();
        let mut pairs = vec![
            ("pregunta", text(&self.pregunta)),
            ("empresa", text(&self.empresa)),
            ("nit", text(&self.nit)),
            ("departamento", maybe(&self.departamento)),
            ("otro", maybe(&self.otro)),
            ("anio", self.anio.map(|year| year.to_string()).unwrap_or_default()),
            ("termino", text(&self.termino)),
            ("poblacion", self.poblacion.map(|one| one.to_string()).unwrap_or_default()),
            ("vende", self.vende.map(|one| one.to_string()).unwrap_or_default()),
            ("ciiu", text(&self.ciiu)),
            ("revisado", text("1")),
        ];
        pairs.extend(self.etapa.iter().map(|stage| ("etapa", stage.to_string())));
        pairs.extend(self.consultar.iter().map(|want| ("consultar", want.to_string())));
        pairs.extend(steps.map(|step| ("quitar", step.to_owned())));
        address(path, pairs)
    }

    /// The fields. Every change draws the plan again.
    pub fn draw(&self, action: &str) -> Html {
        let departments = || {
            let one = |place: &places::Place| Choice::new(place.code, place.short());
            places::departments().map(one).collect::<Vec<_>>()
        };
        let years = YEARS.iter().rev().map(|year| Choice::new(year.to_string(), year.to_string()));
        let stages: Vec<&str> = self.etapa.iter().map(|stage| stage.as_str()).collect();
        let wants: Vec<&str> = self.consultar.iter().map(|want| want.as_str()).collect();
        html! {
            form.fields id=(FORM) method="get" action=(action) data-swap="#plan" data-live
                aria-label="Lo que se busca" {
                (ui::textarea("pregunta", "Tu pregunta").value(&self.pregunta).min(8).max(500))
                (ui::hidden("revisado", 1))
                (ui::text("empresa", "Empresa").value(&self.empresa).max(120).optional())
                (ui::text("nit", "NIT de la empresa").value(&self.nit).max(20).optional())
                (ui::select("departamento", "Departamento", departments())
                    .maybe(self.departamento.as_deref()).optional().placeholder("Ninguno"))
                (ui::select("otro", "Comparar con", departments())
                    .maybe(self.otro.as_deref()).optional().placeholder("Ninguno"))
                (ui::select("anio", "Año", years.collect()).value(self.anio.unwrap_or_else(latest)))
                (ui::text("termino", "Producto o servicio").value(&self.termino).max(80).optional()
                    .hint("Se busca tal como lo escribas."))
                (ui::multi("etapa", "En compras públicas, buscar", &options!(Phase), &stages))
                div {
                    (ui::more("Elegir qué consultar", html! {
                        (ui::multi("consultar", "Además de lo que dice la pregunta", &options!(Want), &wants))
                    }))
                    (ui::more("Decir a quién le vendes", html! {
                        div.fields {
                            (ui::select("vende", "A quién le vendes", options!(Buyer))
                                .maybe(self.vende).optional().placeholder("No lo digo"))
                            (ui::select("poblacion", "De quién hablas", options!(Population))
                                .maybe(self.poblacion).optional().placeholder("No lo digo"))
                            (ui::text("ciiu", "Actividad de ese comprador").value(&self.ciiu).max(4)
                                .pattern("[0-9]{4}").optional()
                                .hint("Los cuatro números del código CIIU que aparecen en el RUT."))
                        }
                    }))
                }
                noscript { button.btn type="submit" { "Ver el plan" } }
            }
        }
    }
}
