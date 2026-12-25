//! Stored verifiers for bearer tokens. The database never holds a usable token.

use std::{collections::HashMap, path::Path};

use argon2::{Argon2, PasswordHasher, PasswordVerifier, password_hash::phc::PasswordHash};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use hmac::{Hmac, KeyInit, Mac};
use parking_lot::Mutex;
use rand::RngExt;
use sha2::Sha256;
use traza_kit::{Error, Result, sha256};

/// Installation key mixed into every token verifier.
pub struct Pepper {
    key: Vec<u8>,
    /// Digest of a proof that already passed, by client. Argon2 is slow on purpose.
    proofs: Mutex<HashMap<String, String>>,
}

impl Pepper {
    /// Reads the key file, creating it on first use with owner-only access.
    pub fn open(path: &Path) -> Result<Self> {
        if !path.exists() {
            let mut key = [0_u8; 48];
            rand::rng().fill(&mut key);
            write_private(path, URL_SAFE_NO_PAD.encode(key).as_bytes())?;
        }
        let key = std::fs::read(path)?;
        if key.len() < 32 {
            return Err(Error::integrity(
                "TOKEN_PEPPER_WEAK",
                "La clave de la instalación es demasiado corta.",
            ));
        }
        Ok(Self { key, proofs: Mutex::default() })
    }

    /// A new secret of 32 random bytes in URL-safe text.
    pub fn token() -> String {
        let mut bytes = [0_u8; 32];
        rand::rng().fill(&mut bytes);
        URL_SAFE_NO_PAD.encode(bytes)
    }

    /// Something that recognizes a text later without keeping it. Nobody can guess the text from
    /// its mark without the key of the installation.
    pub fn mark(&self, text: &str) -> String {
        self.keyed(text)
    }

    fn keyed(&self, token: &str) -> String {
        let mut mac =
            Hmac::<Sha256>::new_from_slice(&self.key).expect("HMAC accepts any key length");
        mac.update(token.as_bytes());
        mac.finalize().into_bytes().iter().map(|byte| format!("{byte:02x}")).collect()
    }

    /// Verifier to store for a token.
    pub fn verifier(&self, token: &str) -> Result<String> {
        Argon2::default()
            .hash_password(self.keyed(token).as_bytes())
            .map(|hash| hash.to_string())
            .map_err(Error::internal)
    }

    pub fn matches(&self, client: &str, token: &str, verifier: &str) -> bool {
        let keyed = self.keyed(token);
        let proof = sha256(format!("{keyed}:{verifier}"));
        if self.proofs.lock().get(client).is_some_and(|known| *known == proof) {
            return true;
        }
        let valid = PasswordHash::new(verifier)
            .is_ok_and(|hash| Argon2::default().verify_password(keyed.as_bytes(), &hash).is_ok());
        if valid {
            let mut proofs = self.proofs.lock();
            if proofs.len() >= 1024 {
                proofs.clear();
            }
            proofs.insert(client.into(), proof);
        }
        valid
    }
}

/// Creates a file that only its owner can read.
pub fn write_private(path: &Path, contents: &[u8]) -> Result<()> {
    use std::io::Write;
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let mut options = std::fs::OpenOptions::new();
    options.write(true).create(true).truncate(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    options.open(path)?.write_all(contents)?;
    Ok(())
}
