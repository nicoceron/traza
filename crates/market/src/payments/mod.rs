//! How long a public body takes to pay a company, by the dates that it registered in SECOP II.
//! Whoever does not have the number of a company counts as a person and stays at the source.

mod board;
mod pace;
mod read;

pub use board::{Board, Boards, Entry, board, possible, prepare};
pub use pace::{LEAST, Pace, Span, Wait, wait_of, years};
pub use read::{Invoice, Invoices, of_buyer, of_contract, paces_of};
