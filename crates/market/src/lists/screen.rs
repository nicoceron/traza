//! Compares one company or person with every list.
//!
//! Only the same number or the same words are possible matches. A name that merely looks alike,
//! or that carries another number, is shown apart and never counts as one.

use std::collections::BTreeMap;

use futures::future::join_all;
use serde::{Deserialize, Serialize, Serializer};
use traza_access::plan::{self, Compared};
use traza_db::{Actor, Key};
use traza_kit::{At, Error, Result, choice, nit};
use traza_net::{
    Lake, Select, Via,
    lake::{LocalTable, any, eq, has_any, one_of},
};
use traza_source::capability;
use traza_web::App;

use super::{
    LISTS, List, colombia,
    entry::{Entry, Trust, Who},
    explain,
    keep::{self, Kept, Part},
    read::closed,
};
use crate::{
    companies::{
        Company, name_of,
        procurement::{self, Account},
    },
    contracts::is_company,
    names::{Likeness, Name},
    portal::{self, refused},
};

/// Possible matches shown for one list. More than these is a search that says nothing.
const HITS: usize = 50;
const SIMILAR: usize = 8;
/// Names with a piece in common that are compared one by one.
const POOL: u32 = 5_000;

/// Whom to look for.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Subject {
    pub name: String,
    /// Other names public directories give to the same company.
    pub other_names: Vec<String>,
    /// Digits of a tax number, without its check digit, or of an identity document.
    pub number: Option<String>,
    pub who: Option<Who>,
}

impl Subject {
    /// Checks what a person wrote.
    pub fn parse(name: &str, number: Option<&str>) -> Result<Self> {
        let name = name.split_whitespace().collect::<Vec<_>>().join(" ");
        let read = Name::new(&name);
        if !(3..=160).contains(&name.chars().count()) || read.is_empty() {
            return Err(refused("SCREENING_NAME_INVALID", "name"));
        }
        let number = match number.map(str::trim).filter(|text| !text.is_empty()) {
            Some(text) => Some(digits(text)?),
            None => None,
        };
        let who = match &number {
            Some(number) if is_company(number) => Some(Who::Company),
            Some(_) => Some(Who::Person),
            None => read.form().map(|_| Who::Company),
        };
        Ok(Self { name, other_names: Vec::new(), number, who })
    }

    /// The company that one or more directories describe under the same number, main description
    /// first.
    pub fn company<'a>(descriptions: impl IntoIterator<Item = &'a Company>) -> Option<Self> {
        let descriptions: Vec<&Company> = descriptions.into_iter().collect();
        let name = name_of(descriptions.iter().copied())?;
        let known = Name::new(name).key();
        let mut other_names: Vec<String> = Vec::new();
        let every =
            descriptions.iter().flat_map(|one| [&one.name].into_iter().chain(&one.other_names));
        for other in every {
            let key = Name::new(other).key();
            if key != known && !other_names.iter().any(|seen| Name::new(seen).key() == key) {
                other_names.push(other.clone());
            }
        }
        Some(Self {
            name: name.to_owned(),
            other_names,
            number: descriptions.first().map(|company| company.nit.clone()),
            who: Some(Who::Company),
        })
    }

    fn names(&self) -> Vec<Name> {
        std::iter::once(&self.name).chain(&self.other_names).map(|name| Name::new(name)).collect()
    }

    /// The number as it may be shown: complete for a company, only its end for a person.
    pub fn shown_number(&self) -> Option<String> {
        self.number.as_deref().map(shown)
    }
}

/// A tax number is public. An identity document is not, so only its end is shown.
pub(super) fn shown(number: &str) -> String {
    if is_company(number) {
        nit::display(number)
    } else {
        format!("***{}", number.get(number.len().saturating_sub(3)..).unwrap_or_default())
    }
}

fn digits(text: &str) -> Result<String> {
    let number = nit::parse(text).ok_or_else(|| refused("SCREENING_NUMBER_INVALID", "number"))?;
    let cut_short = number.base.len() == 10 && number.base.starts_with(['8', '9']);
    if number.check_digit == nit::CheckDigit::Invalid || cut_short {
        return Err(refused("DIRECTORY_DV_INVALID", "number"));
    }
    Ok(number.base)
}

choice! {
    /// What a list answered about somebody.
    pub enum State {
        Found = "found" => "Posible coincidencia",
        Clear = "clear" => "Sin coincidencias",
        Partial = "partial" => "Consulta incompleta",
        Unread = "unread" => "No consultada",
        Other = "not_applicable" => "No aplica",
    }
}

choice! {
    /// What a record and the subject have in common, the surest first.
    pub enum Link {
        Number = "same_number" => "Mismo número",
        Account = "same_account" => "Misma cuenta en SECOP II",
        Same = "same_name" => "Mismo nombre",
        OtherForm = "same_name_other_legal_form" => "Mismo nombre, otro tipo de sociedad",
        OtherOrder = "same_words_other_order" => "Mismas palabras en otro orden",
        Near = "similar_name" => "Nombre parecido",
    }
}

/// A record of a list beside the reasons to believe, and to doubt, that it is the subject.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Hit {
    pub link: Link,
    /// The number of a person is cut before it gets here.
    pub entry: Entry,
    pub why: Vec<String>,
    pub against: Vec<String>,
}

/// What one list said.
#[derive(Debug, Clone, Serialize)]
pub struct Answer {
    #[serde(serialize_with = "by_id")]
    pub list: &'static List,
    pub state: State,
    /// Companies and people the list had when it was read.
    pub records: u64,
    /// Date the source gives to its list, as it writes it.
    pub published: Option<String>,
    pub read_at: Option<At>,
    /// How the subject was compared, in one sentence.
    pub compared: &'static str,
    /// The same as a stable word.
    pub means: &'static str,
    pub hits: Vec<Hit>,
    /// Alike and not the same. They are never findings.
    pub similar: Vec<Hit>,
    /// There were more possible matches than the ones shown.
    pub cut: bool,
    /// Codes of what this answer leaves out.
    pub gaps: Vec<String>,
    pub trouble: Option<Trouble>,
    pub parts: Vec<Part>,
    /// It was read from the source for this question.
    pub fetched: bool,
    pub sample: bool,
}

fn by_id<S: Serializer>(list: &&'static List, to: S) -> std::result::Result<S::Ok, S::Error> {
    to.serialize_str(list.id)
}

/// Why a list could not be read, or could not be read again.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Trouble {
    pub code: String,
    pub message: String,
}

/// What every list said about one subject.
#[derive(Debug, Clone, Serialize)]
pub struct Screened {
    pub subject: Subject,
    pub checked_at: At,
    pub lists: Vec<Answer>,
}

impl Screened {
    pub fn answer(&self, list: &str) -> Option<&Answer> {
        self.lists.iter().find(|answer| answer.list.id == list)
    }

    pub fn count(&self, state: State) -> usize {
        self.lists.iter().filter(|answer| answer.state == state).count()
    }

    /// Records that somebody should look at.
    pub fn hits(&self) -> usize {
        self.lists.iter().map(|answer| answer.hits.len()).sum()
    }
}

/// Checks one company or person against every list, without touching any case. The plan of the
/// workspace counts each one once a month, and nothing when the lists cannot be asked.
pub async fn screen(app: &App, actor: &Actor, subject: &Subject) -> Result<Screened> {
    let run = format!("screen:{}", Key::random().as_str());
    let who = Compared::new(&subject.name, subject.number.as_deref());
    app.db.write(actor, |tx| plan::admit_company(tx, &who, &run))?;
    let screened = consult(app, subject, &LISTS.iter().collect::<Vec<_>>()).await;
    if screened.is_err() {
        app.db.write(actor, |tx| plan::give_back(tx, &run))?;
    }
    screened
}

/// Asks only some lists, for whoever already counted the company.
pub(super) async fn consult(
    app: &App,
    subject: &Subject,
    lists: &[&'static List],
) -> Result<Screened> {
    capability::require(app, capability::SCREENING)?;
    let accounts = accounts(app, subject).await;
    let answers = lists.iter().map(|list| answer(app, list, subject, accounts.as_deref()));
    let lists = join_all(answers).await;
    capability::require(app, capability::SCREENING)?;
    Ok(Screened { subject: subject.clone(), checked_at: At::now(), lists })
}

/// Accounts of the subject in SECOP II. `None` when nobody could tell.
async fn accounts(app: &App, subject: &Subject) -> Option<Vec<Account>> {
    let number = subject.number.as_deref()?;
    let read = procurement::accounts(app, number).await;
    read.ok().filter(|accounts| !accounts.is_empty())
}

async fn answer(
    app: &App,
    list: &'static List,
    subject: &Subject,
    accounts: Option<&[Account]>,
) -> Answer {
    let mut answer = Answer::new(list, subject, accounts.is_some());
    let read = if list.only_people() {
        person(app, subject, &mut answer).await
    } else {
        stored(app, list, subject, accounts, &mut answer).await
    };
    if let Err(error) = read {
        answer.state = State::Unread;
        answer.trouble = Some(Trouble::of(&closed(app, list).unwrap_or(error)));
    }
    answer
}

impl Trouble {
    fn of(error: &Error) -> Self {
        Self { code: error.code().to_owned(), message: error.message().to_owned() }
    }
}

impl Answer {
    fn new(list: &'static List, subject: &Subject, accounts: bool) -> Self {
        Self {
            list,
            state: State::Unread,
            records: 0,
            published: None,
            read_at: None,
            compared: explain::compared(list, subject, accounts),
            means: explain::means(list, subject, accounts),
            hits: Vec::new(),
            similar: Vec::new(),
            cut: false,
            gaps: Vec::new(),
            trouble: None,
            parts: Vec::new(),
            fetched: false,
            sample: false,
        }
    }

    /// Finding nobody only counts when the whole list was read and is recent.
    fn settle(&mut self, found: Found) {
        self.cut = found.cut || found.hits.len() > HITS;
        self.hits = found.hits;
        self.hits.truncate(HITS);
        self.similar = found.similar;
        self.similar.truncate(SIMILAR);
        self.state = if !self.hits.is_empty() {
            State::Found
        } else if self.cut || !self.gaps.is_empty() {
            State::Partial
        } else {
            State::Clear
        };
    }
}

async fn stored(
    app: &App,
    list: &'static List,
    subject: &Subject,
    accounts: Option<&[Account]>,
    answer: &mut Answer,
) -> Result<()> {
    let kept = keep::current(app, list).await?;
    let found = find(&kept.table, subject, accounts.unwrap_or_default())?;
    let Kept { copy, fetched, failure, .. } = &kept;
    answer.records = copy.records;
    answer.published.clone_from(&copy.published);
    answer.read_at = Some(copy.read_at);
    answer.gaps = kept.gaps();
    answer.trouble = failure.as_ref().map(Trouble::of);
    answer.parts.clone_from(&copy.parts);
    answer.fetched = *fetched;
    answer.sample = copy.sample;
    answer.settle(found);
    Ok(())
}

/// Asks the list that describes only people.
async fn person(app: &App, subject: &Subject, answer: &mut Answer) -> Result<()> {
    if subject.who == Some(Who::Company) {
        answer.state = State::Other;
        return Ok(());
    }
    let lake = app.get::<Lake>();
    let table = portal::publication(app, colombia::DISCIPLINARY, 3600).await?;
    let (entries, rows) = colombia::person(app, subject.number.as_deref(), &subject.name).await?;
    answer.published = table.updated_at.map(At::stamp);
    answer.read_at = Some(rows.evidence.fetched_at);
    answer.sample = portal::sample(lake, colombia::DISCIPLINARY);
    answer.fetched = rows.evidence.via == Via::Live;
    answer.gaps.extend(keep::too_old(rows.evidence.fetched_at));
    answer.trouble = (rows.evidence.via == Via::Stale).then(|| Trouble {
        code: "SOURCE_UNAVAILABLE".into(),
        message: "La fuente oficial no respondió.".into(),
    });
    answer.records = match lake.local(colombia::DISCIPLINARY)? {
        Some(table) => table.manifest.rows,
        None => 0,
    };
    answer.parts = vec![Part {
        url: table.url(),
        read_at: rows.evidence.fetched_at,
        sha256: rows.evidence.sha256.clone(),
        bytes: portal::kept(&rows.rows).1,
        kept_sha256: portal::kept(&entries).0,
    }];
    let names = subject.names();
    let mut found = Found::default();
    found.add(entries.into_iter().filter_map(|entry| judge(subject, &names, &[], entry)));
    found.cut = !rows.evidence.complete;
    answer.settle(found);
    Ok(())
}

#[derive(Default)]
struct Found {
    hits: Vec<Hit>,
    similar: Vec<Hit>,
    cut: bool,
}

/// A record and whether it is a possible match or only looks like one.
type Judged = (bool, Hit);

impl Found {
    /// Keeps the surest reason of each record, best first.
    fn add(&mut self, judged: impl IntoIterator<Item = Judged>) {
        let mut best: BTreeMap<String, Judged> = BTreeMap::new();
        for (finding, hit) in judged {
            let order = |(finding, hit): &Judged| (!finding, hit.link, hit.entry.trust);
            let next = (finding, hit);
            match best.get(&next.1.entry.record) {
                Some(known) if order(known) <= order(&next) => {}
                _ => {
                    best.insert(next.1.entry.record.clone(), next);
                }
            }
        }
        for (finding, hit) in best.into_values() {
            if finding { self.hits.push(hit) } else { self.similar.push(hit) }
        }
        for hits in [&mut self.hits, &mut self.similar] {
            hits.sort_by(|a, b| {
                a.link.cmp(&b.link).then_with(|| b.entry.since.cmp(&a.entry.since))
            });
        }
    }
}

/// Looks in a stored list: first by number, account and whole name, then by pieces of the name.
fn find(table: &LocalTable, subject: &Subject, accounts: &[Account]) -> Result<Found> {
    let names = subject.names();
    let mut wanted = vec![one_of("sorted", names.iter().map(Name::word_key))];
    wanted.extend(subject.number.as_deref().map(|number| eq("number", number)));
    if !accounts.is_empty() {
        wanted.push(one_of("account", accounts.iter().map(|account| account.code.as_str())));
    }
    let list = &table.manifest.dataset;
    let exact = table.select(&Select::from(list).filter(any(wanted)).limit(POOL))?;
    let mut rows = exact.rows;
    let mut cut = !exact.evidence.complete;
    let pieces: Vec<String> = names.iter().flat_map(Name::anchors).collect();
    if !pieces.is_empty() {
        let near = Select::from(list).filter(has_any("plain", &pieces)).limit(POOL);
        let near = table.select(&near)?;
        // Too many alike says nothing about the exact ones, which were all read above.
        rows.extend(near.rows);
    }
    let entries = rows.iter().map(Entry::read).collect::<Result<Vec<_>>>()?;
    let mut found = Found::default();
    found.add(entries.into_iter().filter_map(|entry| judge(subject, &names, accounts, entry)));
    cut |= found.hits.len() > HITS;
    found.cut = cut;
    Ok(found)
}

/// Compares one record with the subject. `None` when they have nothing in common.
fn judge(subject: &Subject, names: &[Name], accounts: &[Account], entry: Entry) -> Option<Judged> {
    let seen = Name::new(&entry.spoken());
    let likeness = names
        .iter()
        .enumerate()
        .filter_map(|(index, name)| Some((index, name.compare(&seen)?)))
        .min_by_key(|(_, likeness)| link(likeness));
    let number = subject.number.as_deref().zip(entry.number.as_deref()).map(|(a, b)| a == b);
    let held = entry.account.as_ref().filter(|_| !accounts.is_empty());
    let held = held.map(|code| accounts.iter().find(|account| account.code == *code));
    let account = held.map(|account| account.is_some());
    let link = match (number, account, &likeness) {
        (Some(true), ..) => Link::Number,
        (_, Some(true), _) => Link::Account,
        (.., Some((_, likeness))) => link(likeness),
        _ => return None,
    };
    let another = matches!(link, Link::Number | Link::Account);
    let other_number = !another && (number == Some(false) || account == Some(false));
    let other_kind = !another && matches!((subject.who, entry.who), (Some(a), Some(b)) if a != b);
    let finding = link != Link::Near && !other_number && !other_kind;
    let mut hit = explain::hit(subject, link, likeness, account, entry);
    if held.flatten().is_some_and(|account| !account.own()) {
        hit.against.push(explain::SHARED_ACCOUNT.to_owned());
    }
    Some((finding, hit))
}

const fn link(likeness: &Likeness) -> Link {
    match likeness {
        Likeness::Same => Link::Same,
        Likeness::OtherForm(..) => Link::OtherForm,
        Likeness::OtherOrder => Link::OtherOrder,
        Likeness::Near(_) => Link::Near,
    }
}

impl Hit {
    /// Whether the record is under another name than its main one.
    pub fn alias(&self) -> bool {
        self.entry.trust != Trust::Main
    }

    /// Whether the sanction has an end and it already passed.
    pub fn ended(&self) -> bool {
        self.entry.until.is_some_and(|until| until < traza_kit::time::today())
    }
}
