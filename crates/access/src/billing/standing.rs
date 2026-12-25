//! Where a workspace stands and what the service sells, as pages and programs read it.

use serde_json::{Value, json};
use traza_kit::choice;
use traza_web::App;

use super::Billing;
use crate::plan::{
    plans,
    term::{Basis, State, Term},
};

choice! {
    pub enum Status {
        Inactive = "inactive" => "Sin plan",
        PaymentRequired = "payment_required" => "Pago pendiente",
        Active = "active" => "Activa",
        Trial = "trial" => "En prueba",
    }
}

/// Where a workspace stands, for its pages and for programs.
#[derive(Debug, Clone)]
pub(crate) struct Standing {
    /// What it has today.
    pub term: Option<Term>,
    /// Polar knows this workspace, so its receipts and its card can be managed there.
    pub portal: bool,
    /// A subscription of it can still charge.
    pub pending: bool,
}

impl Standing {
    pub fn status(&self) -> Status {
        match &self.term {
            Some(term) if term.state == State::Late => Status::PaymentRequired,
            Some(term) if term.basis == Basis::Trial => Status::Trial,
            Some(_) => Status::Active,
            None if self.pending => Status::PaymentRequired,
            None => Status::Inactive,
        }
    }

    /// The same as the contract writes it.
    pub fn json(&self) -> Value {
        let term = self.term.as_ref();
        let late = term.filter(|term| term.state == State::Late);
        json!({
            "status": self.status(),
            "access": term.is_some(),
            "period_end": term.map(|term| term.ends),
            "portal": self.portal,
            "canceling": term.is_some_and(|term| term.canceling),
            "plan": term.map(|term| &term.tier.plan().id),
            "interval": term.and_then(|term| term.every),
            "basis": term.map(|term| term.basis),
            "read_only_at": late.map(Term::until),
        })
    }
}

/// What the public page of the plans says, for programs.
pub(crate) async fn offer(app: &App) -> Value {
    let billing = app.find::<Billing>();
    let payments = match billing {
        Some(billing) => billing.sells(false).await,
        None => false,
    };
    let (trial, days) = plans().trial();
    let all = plans().all.iter().map(|plan| {
        json!({"id": plan.id, "name": plan.name, "price_month": plan.usd_month * 100,
            "price_year": plan.usd_year * 100})
    });
    json!({"enabled": billing.is_some(), "payments": payments, "price": trial.usd_month * 100,
        "currency": "usd", "interval": "month", "trial_days": days,
        "plans": all.collect::<Vec<_>>(),
        "sandbox": billing.is_some_and(|billing| billing.cfg().sandbox)})
}
