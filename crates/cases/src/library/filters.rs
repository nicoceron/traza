//! What a person can filter the cases by, and in which order they come.

use chrono::{Datelike, NaiveDate, TimeDelta};
use serde::{Deserialize, Serialize};
use serde_json::json;
use traza_kit::{
    Error, Identifier, Result, Str, choice,
    text::{fold, words},
};

use crate::{
    folder::CaseStatus,
    queue::Freshness,
    work::{Disposition, Kind, Revision, ShortlistStatus, Stage},
};

choice! {
    /// What a case tracks. A folder whose analysis has not started is also a case.
    pub enum Shelf {
        Opportunity = "opportunity" => "Oportunidad",
        Shortlist = "shortlist" => "Proveedores",
        Relationship = "relationship" => "Contraparte",
        Market = "market" => "Mercado",
        Case = "case" => "Sin análisis",
    }
}

impl From<Kind> for Shelf {
    fn from(kind: Kind) -> Self {
        match kind {
            Kind::Opportunity => Self::Opportunity,
            Kind::Shortlist => Self::Shortlist,
            Kind::Relationship => Self::Relationship,
            Kind::Market => Self::Market,
        }
    }
}

/// Where a case stands. Each kind tracks something different.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(try_from = "String", into = "String")]
pub enum State {
    Decision(Disposition),
    Deal(Stage),
    Quotes(ShortlistStatus),
    Folder(CaseStatus),
}

impl State {
    pub fn all() -> impl Iterator<Item = Self> {
        let decisions = Disposition::ALL.iter().copied().map(Self::Decision);
        let deals = Stage::ALL.iter().copied().map(Self::Deal);
        let quotes = ShortlistStatus::ALL.iter().copied().map(Self::Quotes);
        let folders = CaseStatus::ALL.iter().copied().map(Self::Folder);
        decisions.chain(deals).chain(quotes).chain(folders)
    }

    pub fn of(work: &Revision) -> Self {
        let content = &work.content;
        match (&content.qualification, &content.shortlist) {
            (Some(deal), _) => Self::Deal(deal.status),
            (None, Some(list)) => Self::Quotes(list.status),
            (None, None) => Self::Decision(content.decision.disposition),
        }
    }

    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Decision(value) => value.as_str(),
            Self::Deal(value) => value.as_str(),
            Self::Quotes(value) => value.as_str(),
            Self::Folder(value) => value.as_str(),
        }
    }

    pub const fn label(self) -> &'static str {
        match self {
            Self::Decision(value) => value.label(),
            Self::Deal(value) => value.label(),
            Self::Quotes(value) => value.label(),
            Self::Folder(value) => value.label(),
        }
    }

    /// Its value in an address. Alone, the same word may belong to two kinds.
    pub fn code(self) -> String {
        let of = match self {
            Self::Decision(_) => "decision",
            Self::Deal(_) => "oportunidad",
            Self::Quotes(_) => "seleccion",
            Self::Folder(_) => "caso",
        };
        format!("{of}-{}", self.as_str())
    }
}

impl From<State> for String {
    fn from(state: State) -> Self {
        state.code()
    }
}

impl TryFrom<String> for State {
    type Error = &'static str;
    fn try_from(code: String) -> std::result::Result<Self, Self::Error> {
        Self::all().find(|state| state.code() == code).ok_or("CASE_STATE_UNKNOWN")
    }
}

choice! {
    /// How far the review of the checks of a case has gone.
    pub enum Checks {
        Unreviewed = "unreviewed" => "Con alguna sin revisar",
        Escalated = "escalated" => "Con alguna pedida a otra persona",
        NeedsInformation = "needs_information" => "Con alguna a la que le falta información",
        Complete = "complete" => "Todas revisadas",
    }
}

choice! {
    /// When something in a case has to be looked at again.
    pub enum Due {
        Now = "hoy" => "Venció o vence hoy",
        Week = "semana" => "En 7 días o antes",
        Month = "mes" => "En 30 días o antes",
        Never = "sin-fecha" => "Sin fecha",
    }
}

impl Due {
    /// How far ahead it looks.
    pub(super) fn ahead(self) -> TimeDelta {
        TimeDelta::days(match self {
            Self::Now | Self::Never => 0,
            Self::Week => 7,
            Self::Month => 30,
        })
    }
}

choice! {
    pub enum Order {
        Recent = "reciente" => "Lo último que cambió",
        Next = "proxima" => "Lo que vence primero",
    }
}

choice! {
    /// Which date of a case comes next.
    pub enum Next {
        Decision = "decision" => "Decisión",
        Evidence = "evidence" => "Evidencia",
        Task = "task" => "Tarea",
        Deal = "deal" => "Siguiente paso",
    }
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct LibraryFilters {
    /// Words of the title or of the companies and buyers of the case, an exact NIT or the
    /// identifier of a case.
    pub query: Str<0, 120>,
    pub kind: Option<Shelf>,
    pub owner: Option<Identifier>,
    /// Who has an open task in the case.
    pub assignee: Option<Identifier>,
    /// Who recorded the decision.
    pub reviewer: Option<Identifier>,
    pub checks: Option<Checks>,
    pub state: Option<State>,
    pub freshness: Freshness,
    pub due: Option<Due>,
    /// Calendar days in Colombia, both included.
    pub updated_from: Option<NaiveDate>,
    pub updated_to: Option<NaiveDate>,
    pub order: Order,
}

impl Default for LibraryFilters {
    fn default() -> Self {
        Self {
            query: Str::default(),
            kind: None,
            owner: None,
            assignee: None,
            reviewer: None,
            checks: None,
            state: None,
            freshness: Freshness::All,
            due: None,
            updated_from: None,
            updated_to: None,
            order: Order::Recent,
        }
    }
}

impl LibraryFilters {
    /// Fails when no case could ever match, and says why.
    pub(super) fn check(&self) -> Result<()> {
        let refused = |text: &'static str| Err(Error::invalid("CASE_LIBRARY_QUERY_INVALID", text));
        let days = [self.updated_from, self.updated_to];
        if days.iter().flatten().any(|day| !(2000..=2100).contains(&day.year())) {
            return refused("Elige fechas entre los años 2000 y 2100.");
        }
        if matches!(days, [Some(from), Some(to)] if from > to) {
            return refused("La primera fecha es posterior a la segunda.");
        }
        let people = [&self.owner, &self.assignee, &self.reviewer];
        let analysed = people.iter().any(|person| person.is_some())
            || self.checks.is_some()
            || self.state.is_some_and(|state| !matches!(state, State::Folder(_)));
        if self.kind == Some(Shelf::Case) && analysed {
            return refused(
                "Un caso sin análisis todavía no tiene persona a cargo, tareas, verificaciones ni decisión.",
            );
        }
        Ok(())
    }

    /// The state asked for, in the place of its own column.
    pub(super) fn states(&self) -> [Option<&'static str>; 4] {
        let mut codes = [None; 4];
        if let Some(state) = self.state {
            let place = match state {
                State::Decision(_) => 0,
                State::Deal(_) => 1,
                State::Quotes(_) => 2,
                State::Folder(_) => 3,
            };
            codes[place] = Some(state.as_str());
        }
        codes
    }

    /// The words a case must have, as a JSON list.
    pub(super) fn terms(&self) -> Option<String> {
        let mut terms = words(&self.query);
        // A text made of signs is looked for as it is, not taken for an empty search.
        if terms.is_empty() && !self.query.is_empty() {
            terms.push(fold(&self.query));
        }
        (!terms.is_empty()).then(|| json!(terms).to_string())
    }
}
