//! Asks the antivirus of the installation about a file, when there is one.
//!
//! It speaks the stream protocol of ClamAV, so the file never has to be readable by the
//! antivirus. Without an antivirus Traza still checks the structure of every file, and says on
//! every page that nothing looks for viruses.

use std::{path::PathBuf, time::Duration};

use tokio::{
    io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt},
    net::{TcpStream, UnixStream},
    time::timeout,
};
use traza_kit::{Error, Result};

/// Name stored for a file that only passed the structural checks of Traza.
pub const STRUCTURE_ONLY: &str = "Revisión de estructura de Traza, sin antivirus";

const CHUNK: usize = 64 * 1024;
const MAX_REPLY: u64 = 4_096;
const CONNECT: Duration = Duration::from_secs(5);

#[derive(Debug, Clone)]
enum Place {
    Network(String, u16),
    Socket(PathBuf),
}

/// A ClamAV service.
#[derive(Debug, Clone)]
pub struct Antivirus {
    place: Place,
    limit: Duration,
}

/// What the antivirus said about a file.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Verdict {
    Clean {
        engine: String,
    },
    Infected {
        engine: String,
        signature: String,
    },
    /// It could not answer. `retry` tells whether asking again may help.
    Unavailable {
        code: &'static str,
        retry: bool,
    },
}

impl Antivirus {
    /// Reads where ClamAV listens. `None` when the installation has none.
    pub fn from_env() -> Result<Option<Self>> {
        let text = |name: &str| std::env::var(name).ok().filter(|value| !value.trim().is_empty());
        let incomplete = || {
            Error::invalid(
                "CLAMD_CONFIGURATION_INCOMPLETE",
                "Para usar el antivirus define CPDI_CLAMD_SOCKET, o CPDI_CLAMD_HOST junto con CPDI_CLAMD_PORT.",
            )
        };
        let seconds = match text("CPDI_CLAMD_TIMEOUT_SECONDS") {
            Some(value) => value.trim().parse().map_err(|_| incomplete())?,
            None => 120,
        };
        let port = text("CPDI_CLAMD_PORT").map(|port| port.trim().parse::<u16>()).transpose();
        let port = port.map_err(|_| incomplete())?;
        let place = match (text("CPDI_CLAMD_SOCKET"), text("CPDI_CLAMD_HOST"), port) {
            (Some(path), None, None) => Place::Socket(path.into()),
            (None, Some(host), Some(port)) => Place::Network(host, port),
            (None, None, None) => return Ok(None),
            _ => return Err(incomplete()),
        };
        Ok(Some(Self { place, limit: Duration::from_secs(seconds) }))
    }

    pub async fn check(&self, bytes: &[u8]) -> Verdict {
        match timeout(self.limit, self.ask(bytes)).await {
            Ok(Ok(verdict)) => verdict,
            Ok(Err(code)) => Verdict::Unavailable { code, retry: true },
            Err(_) => Verdict::Unavailable { code: "SCANNER_TIMEOUT", retry: true },
        }
    }

    async fn ask(&self, bytes: &[u8]) -> Result<Verdict, &'static str> {
        let version = self.talk(b"zVERSION\0", None).await?;
        let engine: String = version.splitn(3, '/').take(2).collect::<Vec<_>>().join("/");
        let engine = printable(&engine).unwrap_or_else(|| "ClamAV".into());
        let reply = self.talk(b"zINSTREAM\0", Some(bytes)).await?;
        let answer = reply.strip_prefix("stream: ").unwrap_or(&reply).trim();
        if answer == "OK" {
            return Ok(Verdict::Clean { engine });
        }
        if let Some(name) = answer.strip_suffix(" FOUND") {
            let signature = printable(name).unwrap_or_else(|| "UNKNOWN".into());
            return Ok(Verdict::Infected { engine, signature });
        }
        if reply.contains("size limit exceeded") {
            return Ok(Verdict::Unavailable { code: "SCAN_LIMIT_EXCEEDED", retry: false });
        }
        Err(if reply.ends_with("ERROR") { "SCANNER_ERROR" } else { "SCANNER_PROTOCOL_ERROR" })
    }

    async fn talk(&self, command: &[u8], file: Option<&[u8]>) -> Result<String, &'static str> {
        let unreachable = |_| "SCANNER_UNREACHABLE";
        match &self.place {
            Place::Network(host, port) => {
                let connection = TcpStream::connect((host.as_str(), *port));
                let stream = timeout(CONNECT, connection).await.map_err(|_| "SCANNER_TIMEOUT")?;
                converse(stream.map_err(unreachable)?, command, file).await
            }
            Place::Socket(path) => {
                let connection = UnixStream::connect(path);
                let stream = timeout(CONNECT, connection).await.map_err(|_| "SCANNER_TIMEOUT")?;
                converse(stream.map_err(unreachable)?, command, file).await
            }
        }
    }
}

/// Sends a command, and a file in measured pieces, and reads the answer up to its final zero.
async fn converse(
    mut stream: impl AsyncRead + AsyncWrite + Unpin,
    command: &[u8],
    file: Option<&[u8]>,
) -> Result<String, &'static str> {
    let send = async {
        stream.write_all(command).await?;
        if let Some(file) = file {
            for piece in file.chunks(CHUNK) {
                stream.write_u32(piece.len() as u32).await?;
                stream.write_all(piece).await?;
            }
            stream.write_u32(0).await?;
        }
        stream.flush().await
    };
    // The antivirus closes early when the file passes its own limit, but still explains why.
    let sent = send.await;
    let mut reply = Vec::new();
    let read = (&mut stream).take(MAX_REPLY).read_to_end(&mut reply).await;
    let end = reply.iter().position(|byte| *byte == 0);
    match (end, read) {
        (Some(end), _) => {
            String::from_utf8(reply[..end].to_vec()).map_err(|_| "SCANNER_PROTOCOL_ERROR")
        }
        (None, Err(_)) => Err("SCANNER_UNREACHABLE"),
        (None, Ok(_)) if sent.is_err() => Err("SCANNER_UNREACHABLE"),
        (None, Ok(_)) => Err("SCANNER_PROTOCOL_ERROR"),
    }
}

fn printable(text: &str) -> Option<String> {
    let text = text.trim();
    let valid = !text.is_empty() && text.len() <= 200 && !text.chars().any(char::is_control);
    valid.then(|| text.to_owned())
}
