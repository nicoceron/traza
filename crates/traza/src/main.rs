//! Traza in one program: the server, its pages, its API and the commands that look after it.

mod bring;
mod cli;
mod commands;
mod copies;
mod demo;
mod folder;
mod found;
mod open;
mod pages;
mod slices;
mod start;
mod supply;
mod tables;

use std::process::ExitCode;

use traza_kit::Kind;

use cli::Command;

/// The version people read and the API answers.
pub const RELEASE: &str = match option_env!("TRAZA_RELEASE") {
    Some(release) => release,
    None => env!("CARGO_PKG_VERSION"),
};

fn main() -> ExitCode {
    // Traza opens each file it receives in a copy of itself that can do nothing else.
    traza_records::reader::answer_and_exit();
    run()
}

#[tokio::main]
async fn run() -> ExitCode {
    let line = cli::read();
    let options = &line.options;
    let done = start::calendar();
    let done = match line.command {
        _ if done.is_err() => done,
        None => start::run(options, false).await,
        Some(Command::Demo) => start::run(options, true).await,
        Some(Command::Link { person }) => commands::link(options, &person),
        Some(Command::Data { supply, tables }) => commands::data(options, supply, &tables),
        Some(Command::Mail { to }) => commands::mail(options, &to).await,
        Some(Command::Copy { file }) => commands::copy(options, file),
        Some(Command::Restore { file }) => commands::restore(options, &file),
        Some(Command::Check) => commands::check(options),
    };
    let Err(error) = done else { return ExitCode::SUCCESS };
    // Whoever is at the terminal is also who can solve what failed inside.
    if error.kind() == Kind::Internal {
        eprintln!("{error}");
    } else {
        eprintln!("{}", error.message());
    }
    ExitCode::FAILURE
}
