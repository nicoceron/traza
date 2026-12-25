//! Answers a question: talks with Claude, reads what it asks for and checks what it says. A
//! question that is left halfway is not asked again by itself, because every time costs money.

use anthropic::types::beta::messages::{BetaToolResultBlockParam, BetaToolUseBlock};
use chrono::TimeDelta;
use futures::future::join_all;
use rust_decimal::Decimal;
use traza_db::{Actor, Key};
use traza_kit::{At, Error, Kind as Trouble, Result, env::Secret, fmt};
use traza_net::Lake;
use traza_web::{Caller, Shared};

use super::{
    CALLS, COST, Ending, PATIENCE, Question, State, Status, TURNS,
    check::{self, Asked},
    claude::{Claude, Step, Talk},
    desk::{Desk, Record},
    key::{Assistant, Model},
    say::{self, Class, Written},
    store,
    tools::{self, Bench, Read, Tool},
};

const KIND: &str = "assistant";
/// How long a question may stand still before it counts as left halfway.
const STILL: TimeDelta = TimeDelta::seconds(5);

/// Keeps a question and begins to answer it. The same key never asks twice.
pub fn ask(caller: &Caller, key: &Key, question: &Question) -> Result<State> {
    if let Some(state) = caller.read(|tx| store::same(tx, key, question))? {
        return Ok(state);
    }
    let assistant = caller.get::<Assistant>();
    let (secret, model) = caller.read(|tx| assistant.open(tx))?;
    let place = assistant.places.clone().try_acquire_owned().map_err(|_| {
        Error::unavailable(
            "AGENT_BUSY",
            "Hay muchas preguntas en espera. Vuelve a intentarlo en unos minutos.",
        )
    })?;
    let turns = assistant.turns.clone();
    let state = caller.write(|tx| store::begin(tx, key, question))?;
    let work = Work {
        caller: caller.clone(),
        run: state.agent_run_id.clone(),
        question: question.clone(),
        secret,
        model,
    };
    caller.app.start(KIND, &state.agent_run_id, usize::MAX, async move {
        let _place = place;
        let _turn = turns.acquire_owned().await.map_err(Error::internal)?;
        work.run().await
    });
    Ok(state)
}

/// Ends the questions that this program left halfway when it closed.
pub async fn forget(app: Shared) -> Result<()> {
    let then = At::now() - STILL;
    let left = app.db.read(&Actor::system(KIND), |tx| store::unfinished(tx, then))?;
    for (tenant, run) in left.iter().filter(|(_, run)| !app.is_going(KIND, run)) {
        let ending = Ending::without(Status::Failed, "AGENT_INTERRUPTED");
        let actor = Actor::system(KIND).within(tenant);
        app.db.write(&actor, |tx| store::finish(tx, run, &ending))?;
    }
    Ok(())
}

struct Work {
    caller: Caller,
    run: String,
    question: Question,
    secret: Secret,
    model: Model,
}

/// What is said to a reader that nobody will ask.
fn no_more() -> Error {
    Error::policy(
        "AGENT_TOOL_LIMIT_REACHED",
        "Ya no hay más consultas. Responde con lo que tienes.",
    )
}

impl Work {
    async fn run(self) -> Result<()> {
        if !self.caller.write(|tx| store::take(tx, &self.run))? {
            return Ok(());
        }
        let ending = match tokio::time::timeout(PATIENCE, self.answer()).await {
            Ok(Ok(ending)) => ending,
            Ok(Err(error)) if error.is("AGENT_RUN_NOT_FOUND") => return Ok(()),
            Ok(Err(error)) => {
                tracing::warn!(run = self.run, code = error.code(), "a question got no answer");
                let known = error.kind() != Trouble::Internal;
                let code = if known { error.code() } else { "AGENT_MODEL_RUNTIME_FAILED" };
                Ending::without(Status::Failed, code)
            }
            Err(_) => Ending::without(Status::Failed, "AGENT_TIMEOUT"),
        };
        self.caller.write(|tx| store::finish(tx, &self.run, &ending))
    }

    /// The title of the case that the question is about.
    fn case(&self) -> Result<Option<String>> {
        let Some(case) = &self.question.case_id else { return Ok(None) };
        let open = self.caller.read(|tx| traza_cases::folder::open(tx, case))?;
        Ok(Some(open.summary.title))
    }

    fn begin(&self, claude: &Claude, tools: &[Tool]) -> Result<Talk> {
        let kept = self.caller.get::<Lake>().downloaded()?;
        let sample = kept.iter().any(|table| table.manifest.sample);
        let today = At::now().local_date();
        let first = say::first(&self.question, self.case()?.as_deref(), sample, today);
        Ok(claude.talk::<Written>(say::ABOUT, first, tools::definitions(tools)))
    }

    async fn answer(&self) -> Result<Ending> {
        let case = self.question.case_id.as_ref().map(ToString::to_string);
        let bench = Bench { caller: self.caller.clone(), case };
        let tools = tools::offered(&bench)?;
        let claude = Claude::new(self.caller.get::<Lake>().net(), &self.secret, self.model)?;
        let mut talk = self.begin(&claude, &tools)?;
        let asked = Asked::new(&self.question.question);
        let mut desk = Desk::default();
        let (mut calls, mut wasted, mut corrected) = (0, false, false);
        for _ in 0..TURNS {
            let reply = claude.turn(&mut talk).await?;
            let cost = self.caller.write(|tx| store::spend(tx, &self.run, reply.cost_usd))?;
            let Some(cost) = cost else { return Err(gone()) };
            let written = match reply.step {
                Step::Calls(_) if cost >= COST => {
                    return Ok(Ending::without(Status::Blocked, "AGENT_COST_LIMIT_EXCEEDED"));
                }
                Step::Calls(wanted) => {
                    let room = if enough(cost) { CALLS.saturating_sub(calls) } else { 0 };
                    calls += wanted.len();
                    talk.found(self.read(&bench, &mut desk, &tools, &wanted, room).await?);
                    continue;
                }
                Step::Refused => {
                    return Ok(Ending::without(Status::Blocked, "AGENT_PROHIBITED_USE"));
                }
                Step::Answer(text) => {
                    let written = serde_json::from_str::<Written>(&text).ok();
                    if written.is_none() {
                        talk.say(
                            "Esa respuesta no tiene la forma que se pidió. Escríbela otra vez."
                                .into(),
                        );
                    }
                    written
                }
                Step::Nothing => None,
            };
            let Some(written) = written else {
                if wasted {
                    return Ok(Ending::without(Status::Failed, "AGENT_MODEL_RUNTIME_FAILED"));
                }
                wasted = true;
                continue;
            };
            let (parts, faults) = say::supported(&written, &desk, &asked);
            if !faults.is_empty() && !corrected && cost < COST {
                corrected = true;
                talk.say(say::again(&faults));
                continue;
            }
            let mut ending = ending(written, parts, faults.len(), &desk, &asked);
            ending.model = Some(reply.model);
            return Ok(ending);
        }
        Ok(Ending::without(Status::Blocked, "AGENT_TOOL_LIMIT_REACHED"))
    }

    /// Makes the calls of a turn at once. What each one found is put on the desk in order.
    async fn read(
        &self,
        bench: &Bench,
        desk: &mut Desk,
        tools: &[Tool],
        wanted: &[BetaToolUseBlock],
        room: usize,
    ) -> Result<Vec<BetaToolResultBlockParam>> {
        let before = &*desk;
        let reads = join_all(wanted.iter().enumerate().map(|(at, call)| async move {
            if at < room && !before.full() {
                tools::call(bench, before, tools, &call.name, &call.input).await
            } else {
                Read::skipped(&call.name, &call.input, no_more())
            }
        }));
        let mut results = Vec::new();
        for (call, read) in wanted.iter().zip(reads.await) {
            let files = read.files();
            let told = read.tell(desk);
            self.caller.write(|tx| store::note(tx, &self.run, &told.receipt, &files))?;
            results.push(if told.receipt.failed() {
                call.error_result(told.text)
            } else {
                call.result(told.text)
            });
        }
        Ok(results)
    }
}

/// The records that an answer cites, and after them the ones that its calculations used.
fn proofs(parts: &[say::Part], desk: &Desk) -> Vec<Record> {
    let mut ids = say::cited(parts);
    let mut at = 0;
    while let Some(record) = ids.get(at).and_then(|id| desk.get(id)) {
        for from in &record.derived_from {
            if !ids.contains(from) {
                ids.push(from.clone());
            }
        }
        at += 1;
    }
    ids.iter().filter_map(|id| desk.get(id)).cloned().collect()
}

fn gone() -> Error {
    Error::missing("AGENT_RUN_NOT_FOUND", "Esa pregunta ya no existe.")
}

/// Whether there is money for more than the answer.
fn enough(cost: Decimal) -> bool {
    cost < COST * Decimal::new(8, 1)
}

/// The answer as it stays, after taking out what the records do not support.
fn ending(
    written: Written,
    parts: Vec<say::Part>,
    left_out: usize,
    desk: &Desk,
    asked: &Asked,
) -> Ending {
    let mut caveats = check::loose(desk, asked, written.advertencias);
    if left_out > 0 {
        let what = fmt::count(left_out as i64, "frase", "frases");
        caveats.push(format!("Traza quitó {what} que los registros no respaldan."));
    }
    let answers = parts.iter().flat_map(|part| &part.frases).any(|one| one.clase != Class::Limite);
    let status = match (written.fuera_de_traza, answers) {
        (true, _) => Status::Blocked,
        (false, true) => Status::Completed,
        (false, false) => Status::Insufficient,
    };
    Ending {
        status,
        reason: written.fuera_de_traza.then(|| "AGENT_PROHIBITED_USE".into()),
        model: None,
        records: proofs(&parts, desk),
        caveats,
        unresolved: check::loose(desk, asked, written.sin_responder),
        sample: desk.all().iter().any(|record| record.is_sample()),
        parts,
    }
}
