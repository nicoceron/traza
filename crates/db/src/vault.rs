//! Secrets that Traza has to read again, such as the ones that sign messages to other systems.
//! They are stored in the Fernet format, so what earlier versions sealed still opens.

use std::{
    path::{Path, PathBuf},
    sync::OnceLock,
};

use aws_lc_rs::{
    cipher::{
        AES_128, DecryptionContext, PaddedBlockDecryptingKey, PaddedBlockEncryptingKey,
        UnboundCipherKey,
    },
    iv::FixedLength,
};
use base64::{Engine, engine::general_purpose::URL_SAFE};
use hmac::{Hmac, KeyInit, Mac};
use rand::RngExt;
use sha2::Sha256;
use traza_kit::{At, Error, Result, env};

use crate::write_private;

const VERSION: u8 = 0x80;
/// Version, instant and initialization vector, before the sealed text.
const HEAD: usize = 1 + 8 + 16;
const PROOF: usize = 32;

/// Where the vault of a workspace is. Its key is made the first time that somebody needs one.
pub struct Safe {
    file: PathBuf,
    vault: OnceLock<Vault>,
}

impl Safe {
    /// The key file that whoever installed Traza chose, or the one of the workspace.
    pub fn of(data: &Path) -> Self {
        let chosen = ["TRAZA_VAULT_KEY_FILE", "CPDI_WEBHOOK_VAULT_KEY_FILE"];
        let chosen = chosen.into_iter().find_map(env::text).map(PathBuf::from);
        Self { file: chosen.unwrap_or_else(|| data.join(Vault::FILE)), vault: OnceLock::new() }
    }

    pub fn vault(&self) -> Result<&Vault> {
        if let Some(vault) = self.vault.get() {
            return Ok(vault);
        }
        let opened = Vault::open(&self.file)?;
        Ok(self.vault.get_or_init(|| opened))
    }
}

/// Key that seals them. Copies of a workspace carry it, because without it they cannot be read.
pub struct Vault {
    signing: [u8; 16],
    sealing: [u8; 16],
}

fn unreadable() -> Error {
    Error::integrity("SECRET_UNREADABLE", "Traza no puede abrir ese secreto con su clave actual.")
}

impl Vault {
    /// Name of its file in the folder of a workspace.
    pub const FILE: &str = "vault";

    /// Reads the key file, creating it on first use with owner-only access.
    pub fn open(path: &Path) -> Result<Self> {
        if !path.exists() {
            let mut key = [0_u8; 32];
            rand::rng().fill(&mut key);
            write_private(path, URL_SAFE.encode(key).as_bytes())?;
        }
        let key = URL_SAFE.decode(std::fs::read_to_string(path)?.trim()).unwrap_or_default();
        let (Some(signing), Some(sealing), 32) = (key.first_chunk(), key.last_chunk(), key.len())
        else {
            return Err(Error::integrity(
                "VAULT_KEY_INVALID",
                "El archivo con la clave de los secretos está dañado.",
            ));
        };
        Ok(Self { signing: *signing, sealing: *sealing })
    }

    /// What only the holder of a random token can open. The key is not kept anywhere.
    pub fn of(token: &str) -> Self {
        let mut key =
            Hmac::<Sha256>::new_from_slice(token.as_bytes()).expect("HMAC accepts any key length");
        key.update(b"traza vault");
        let key = key.finalize().into_bytes();
        let half = |at: usize| std::array::from_fn(|byte| key[at + byte]);
        Self { signing: half(0), sealing: half(16) }
    }

    fn proof(&self, sealed: &[u8]) -> Hmac<Sha256> {
        let mut proof =
            Hmac::<Sha256>::new_from_slice(&self.signing).expect("HMAC accepts any key length");
        proof.update(sealed);
        proof
    }

    fn key(&self) -> Result<UnboundCipherKey> {
        UnboundCipherKey::new(&AES_128, &self.sealing).map_err(Error::internal)
    }

    pub fn seal(&self, secret: &str) -> Result<String> {
        let mut text = secret.as_bytes().to_vec();
        let key = PaddedBlockEncryptingKey::cbc_pkcs7(self.key()?).map_err(Error::internal)?;
        let DecryptionContext::Iv128(iv) = key.encrypt(&mut text).map_err(Error::internal)? else {
            return Err(Error::internal("the cipher used no initialization vector"));
        };
        let mut sealed = vec![VERSION];
        sealed.extend(At::now().timestamp().to_be_bytes());
        sealed.extend(iv.as_ref());
        sealed.extend(text);
        let proof = self.proof(&sealed).finalize().into_bytes();
        sealed.extend(proof);
        Ok(URL_SAFE.encode(sealed))
    }

    pub fn unseal(&self, sealed: &str) -> Result<String> {
        let sealed = URL_SAFE.decode(sealed).map_err(|_| unreadable())?;
        if sealed.len() <= HEAD + PROOF || sealed[0] != VERSION {
            return Err(unreadable());
        }
        let (body, proof) = sealed.split_at(sealed.len() - PROOF);
        self.proof(body).verify_slice(proof).map_err(|_| unreadable())?;
        let iv: [u8; 16] = body[HEAD - 16..HEAD].try_into().map_err(|_| unreadable())?;
        let mut text = body[HEAD..].to_vec();
        let key = PaddedBlockDecryptingKey::cbc_pkcs7(self.key()?).map_err(Error::internal)?;
        let context = DecryptionContext::Iv128(FixedLength::from(iv));
        let text = key.decrypt(&mut text, context).map_err(|_| unreadable())?;
        String::from_utf8(text.to_vec()).map_err(|_| unreadable())
    }
}
