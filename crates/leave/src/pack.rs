//! Puts files in a ZIP while they are being written, and sends it piece by piece. Neither the
//! whole copy nor a whole list is ever in memory.

use std::io::{BufWriter, Error, Result, Write};

use chrono::{Datelike, Timelike};
use futures::stream;
use tokio::sync::mpsc;
use traza_kit::At;
use traza_web::axum::body::{Body, Bytes};
use zip::{DateTime, ZipWriter, write::SimpleFileOptions};

/// How much is written before it is sent.
const PIECE: usize = 1 << 16;
/// What is already compressed inside takes long and gains nothing.
const DENSE: &[&str] = &["pdf", "zip", "xlsx", "docx", "png", "jpg", "jpeg", "webp"];

enum Step {
    /// A new file. What comes next goes in it.
    File(String),
    Bytes(Bytes),
    End,
}

/// The way in of a ZIP. Everything fails once whoever was receiving it leaves.
#[derive(Clone)]
pub struct Pack(mpsc::Sender<Step>);

fn left() -> traza_kit::Error {
    traza_kit::Error::unavailable("COPY_NOT_WANTED", "Nadie está esperando esta copia.")
}

impl Pack {
    /// An empty ZIP and the body of the answer that carries it.
    pub fn new() -> (Self, Body) {
        let (steps, files) = mpsc::channel(8);
        let (pieces, sent) = mpsc::channel(4);
        tokio::task::spawn_blocking(move || {
            // A copy that ends halfway must not look finished: the browser sees that it broke.
            if let Err(error) = write(files, pieces.clone()) {
                let _ = pieces.blocking_send(Err(error));
            }
        });
        let body = stream::unfold(sent, async |mut sent: mpsc::Receiver<Result<Bytes>>| {
            sent.recv().await.map(|piece| (piece, sent))
        });
        (Self(steps), Body::from_stream(body))
    }

    pub async fn file(&self, name: &str, bytes: impl Into<Bytes>) -> traza_kit::Result<()> {
        self.step(Step::File(name.into())).await?;
        self.step(Step::Bytes(bytes.into())).await
    }

    pub async fn finish(self) -> traza_kit::Result<()> {
        self.step(Step::End).await
    }

    async fn step(&self, step: Step) -> traza_kit::Result<()> {
        self.0.send(step).await.map_err(|_| left())
    }

    /// Starts a file from work that does not wait, such as reading the database.
    pub fn begin(&self, name: &str) -> traza_kit::Result<()> {
        self.0.blocking_send(Step::File(name.into())).map_err(|_| left())
    }

    /// Goes on with the file that [`Pack::begin`] started.
    pub fn add(&self, bytes: impl Into<Bytes>) -> traza_kit::Result<()> {
        self.0.blocking_send(Step::Bytes(bytes.into())).map_err(|_| left())
    }
}

struct Pieces(mpsc::Sender<Result<Bytes>>);

impl Write for Pieces {
    fn write(&mut self, bytes: &[u8]) -> Result<usize> {
        let piece = Bytes::copy_from_slice(bytes);
        self.0.blocking_send(Ok(piece)).map_err(|_| Error::other("nobody is receiving it"))?;
        Ok(bytes.len())
    }

    fn flush(&mut self) -> Result<()> {
        Ok(())
    }
}

/// The moment of the copy, as the clock of whoever keeps it would say.
fn now() -> DateTime {
    let now = At::now().local();
    let small = |number: u32| u8::try_from(number).unwrap_or_default();
    let year = u16::try_from(now.year()).unwrap_or_default();
    let (month, day) = (small(now.month()), small(now.day()));
    let (hour, minute, second) = (small(now.hour()), small(now.minute()), small(now.second()));
    DateTime::from_date_and_time(year, month, day, hour, minute, second).unwrap_or_default()
}

fn write(mut steps: mpsc::Receiver<Step>, pieces: mpsc::Sender<Result<Bytes>>) -> Result<()> {
    let mut zip = ZipWriter::new_stream(BufWriter::with_capacity(PIECE, Pieces(pieces)));
    let now = now();
    loop {
        match steps.blocking_recv() {
            Some(Step::File(name)) => {
                let ending = name.rsplit('.').next().unwrap_or_default();
                let level = if DENSE.contains(&ending) { 1 } else { 6 };
                let options = SimpleFileOptions::default()
                    .last_modified_time(now)
                    .compression_level(Some(level));
                zip.start_file(name, options)?;
            }
            Some(Step::Bytes(bytes)) => zip.write_all(&bytes)?,
            Some(Step::End) => break,
            None => return Err(Error::other("the copy stopped before its end")),
        }
    }
    zip.finish()?.into_inner().flush()
}
