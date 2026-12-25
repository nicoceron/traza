//! Talks with Claude, the model of Anthropic. Nothing else in Traza does.

use std::time::Duration;

use anthropic::{
    ApiErrorKind, CallError, Client,
    types::beta::messages::{
        BetaCacheControl, BetaContentBlock, BetaEffortLevel, BetaFallbacksParam,
        BetaIterationsUsageItem, BetaJsonOutputFormat, BetaMessage, BetaMessageParam,
        BetaOutputConfig, BetaStopReason, BetaTextBlockParam, BetaTool, BetaToolResultBlockParam,
        BetaToolUseBlock, MessageCreateParams,
    },
};
use rust_decimal::Decimal;
use schemars::JsonSchema;
use traza_kit::{Error, Result, env::Secret, text::capital};
use traza_net::Net;
use url::Url;

use super::key::Model;

const HOME: &str = "https://api.anthropic.com/";
/// Lets another model finish an answer that the first one refuses.
const FALLBACK: &str = "server-side-fallback-2026-07-01";
/// Tokens that one turn may write, thinking included.
const ROOM: i64 = 16_000;
const PATIENCE: Duration = Duration::from_mins(5);
const LARGEST: usize = 8_000_000;

pub struct Claude {
    client: Client,
    model: Model,
}

/// One question and everything said to answer it. It only grows, so that each turn reads from
/// the cache what the ones before already sent.
pub struct Talk(MessageCreateParams);

/// What Claude does next.
pub enum Step {
    /// Asks some readers.
    Calls(Vec<BetaToolUseBlock>),
    /// Says its answer, which somebody still has to check.
    Answer(String),
    /// Does not want to answer.
    Refused,
    /// Nothing that can be used. Asking again may go well.
    Nothing,
}

pub struct Reply {
    pub step: Step,
    pub cost_usd: Decimal,
    /// The one that answered, which may be another than the one that was asked.
    pub model: String,
}

impl Claude {
    pub fn new(net: &Net, key: &Secret, model: Model) -> Result<Self> {
        let home = net.route(&Url::parse(HOME).map_err(Error::internal)?);
        let client = Client::builder()
            .api_key(key.expose())
            .base_url(home)
            .no_proxy()
            .timeout(PATIENCE)
            .connect_timeout(Duration::from_secs(10))
            .max_retries(2)
            .max_redirects(0)
            .max_response_bytes(LARGEST)
            .build()
            .map_err(Error::internal)?;
        Ok(Self { client, model })
    }

    /// Whether the key works and may use the model. It costs nothing.
    pub async fn check(&self) -> Result<()> {
        let asked = self.client.models().retrieve(self.model.as_str()).await;
        asked.map(drop).map_err(|error| failed(&error))
    }

    /// Begins a talk whose answers have the form of `T`.
    pub fn talk<T: JsonSchema>(&self, about: &str, question: String, tools: Vec<BetaTool>) -> Talk {
        let about = BetaTextBlockParam::new(about).cache_control(BetaCacheControl::ephemeral());
        let form = BetaOutputConfig::new()
            .effort(BetaEffortLevel::Medium)
            .format(BetaJsonOutputFormat::for_type::<T>());
        let question = [BetaMessageParam::user(question)];
        let params = MessageCreateParams::new(self.model.as_str(), question, ROOM)
            .add_beta(FALLBACK)
            .fallbacks(BetaFallbacksParam::Default)
            .system([about])
            .cache_control(BetaCacheControl::ephemeral())
            .output_config(form);
        Talk(tools.into_iter().fold(params, |params, tool| params.add_tool(tool)))
    }

    pub async fn turn(&self, talk: &mut Talk) -> Result<Reply> {
        let asked = self.client.beta().messages().create(&talk.0).await;
        let mut message = asked.map_err(|error| failed(&error))?;
        let (cost_usd, model) = (cost(&message), message.model.to_string());
        clean(&mut message);
        let step = match message.stop_reason {
            Some(BetaStopReason::ToolUse) => Step::Calls(message.tool_uses().cloned().collect()),
            Some(BetaStopReason::EndTurn) => Step::Answer(message.text()),
            Some(BetaStopReason::Refusal) => Step::Refused,
            // What a turn that was cut asks for may be half written, so nobody runs it.
            ref other => {
                tracing::warn!(reason = ?other, "a turn of the assistant cannot be used");
                Step::Nothing
            }
        };
        if matches!(step, Step::Calls(_) | Step::Answer(_)) {
            talk.0.messages.push(message.into());
        }
        Ok(Reply { step, cost_usd, model })
    }
}

impl Talk {
    pub fn say(&mut self, text: String) {
        self.0.messages.push(BetaMessageParam::user(text));
    }

    /// Gives back what every reader of a turn found, all at once.
    pub fn found(&mut self, results: Vec<BetaToolResultBlockParam>) {
        self.0.messages.push(BetaMessageParam::user(results));
    }
}

/// Leaves what may be sent back: nothing empty, and nothing that a model which refused was
/// thinking or asking for.
fn clean(message: &mut BetaMessage) {
    let last = message.content.iter().rposition(|block| block.kind() == "fallback");
    let mut at = 0;
    message.content.retain(|block| {
        let refused = last.is_some_and(|last| at < last)
            && matches!(block.kind(), "thinking" | "redacted_thinking" | "tool_use");
        at += 1;
        !refused && !matches!(block, BetaContentBlock::Text(text) if text.text.is_empty())
    });
}

/// The name of a model as people say it: `claude-opus-5-6` is Claude Opus 5.6.
pub fn called(model: &str) -> String {
    let mut name = String::new();
    // A long number at the end is the date of the model.
    for part in model.split('-').filter(|part| part.len() < 6 || !figure(part)) {
        if !name.is_empty() {
            name.push(if figure(part) && name.ends_with(|c: char| c.is_ascii_digit()) {
                '.'
            } else {
                ' '
            });
        }
        name.push_str(&capital(part));
    }
    name
}

fn figure(text: &str) -> bool {
    text.bytes().all(|byte| byte.is_ascii_digit())
}

/// Hundredths of a dollar for a million tokens: read, written, read again from the cache, and
/// kept in it.
fn prices(model: &str) -> [i64; 4] {
    match model {
        "claude-opus-5-6" | "claude-opus-5-5" => [400, 2_000, 20, 500],
        "claude-sonnet-5-6" | "claude-sonnet-5-5" => [200, 1_000, 10, 250],
        // The dearest of those that may finish an answer.
        _ => [500, 2_500, 50, 625],
    }
}

/// What a turn costs at the published prices, counting the model that refused.
fn cost(message: &BetaMessage) -> Decimal {
    let priced = |model: &str, tokens: [i64; 4]| -> i64 {
        prices(model).iter().zip(tokens).map(|(price, tokens)| price * tokens.max(0)).sum()
    };
    let usage = &message.usage;
    let turns = usage.iterations.iter().flatten().filter_map(|turn| {
        let (model, tokens) = match turn {
            BetaIterationsUsageItem::Message(turn) => (
                turn.model.as_ref().unwrap_or(&message.model),
                [
                    turn.input_tokens,
                    turn.output_tokens,
                    turn.cache_read_input_tokens,
                    turn.cache_creation_input_tokens,
                ],
            ),
            BetaIterationsUsageItem::FallbackMessage(turn) => (
                &turn.model,
                [
                    turn.input_tokens,
                    turn.output_tokens,
                    turn.cache_read_input_tokens,
                    turn.cache_creation_input_tokens,
                ],
            ),
            _ => return None,
        };
        Some(priced(model.as_str(), tokens))
    });
    let each: i64 = turns.sum();
    let whole = || {
        let again = usage.cache_read_input_tokens.unwrap_or(0);
        let kept = usage.cache_creation_input_tokens.unwrap_or(0);
        priced(message.model.as_str(), [usage.input_tokens, usage.output_tokens, again, kept])
    };
    Decimal::new(if each > 0 { each } else { whole() }, 8)
}

fn failed(error: &CallError) -> Error {
    let kind = match error {
        CallError::Api(error) => Some(error.kind()),
        _ => None,
    };
    let (code, why) = match (error, kind) {
        (_, Some(ApiErrorKind::Authentication | ApiErrorKind::PermissionDenied)) => {
            ("AGENT_KEY_REJECTED", "Anthropic no aceptó la clave del asistente.")
        }
        (_, Some(ApiErrorKind::PaymentRequired)) => {
            ("AGENT_NO_CREDIT", "La cuenta de Anthropic se quedó sin saldo.")
        }
        (_, Some(ApiErrorKind::NotFound)) => (
            "AGENT_MODEL_UNAVAILABLE",
            "Esa cuenta de Anthropic no puede usar este modelo. Escoge otro.",
        ),
        (
            _,
            Some(
                ApiErrorKind::RateLimit
                | ApiErrorKind::Overloaded
                | ApiErrorKind::ServiceUnavailable,
            ),
        ) => ("AGENT_MODEL_BUSY", "Claude está muy ocupado ahora. Vuelve a preguntar en un rato."),
        (CallError::Timeout(_), _) => ("AGENT_TIMEOUT", "Claude tardó demasiado en responder."),
        (CallError::Connection(_), _) => {
            ("AGENT_UNREACHABLE", "No pudimos conectarnos con Anthropic.")
        }
        _ => ("AGENT_MODEL_RUNTIME_FAILED", "Claude no pudo responder."),
    };
    tracing::warn!(code, ?kind, "Claude did not answer");
    Error::unavailable(code, why)
}
