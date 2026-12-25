//! Values already read and accepted in made-up documents, ready to be cited in any case.

use traza_cases::{
    citation::{self, Bound, Citation, DocumentText, ExtractionReview, Resolved},
    work::{Provenance, Revision},
};
use traza_kit::{Digest, Error, Identifier, Result, digest};

const READ: [(&str, &str); 3] = [
    ("Bodega Norte, Medellín", "La mercancía sale de la Bodega Norte, Medellín, los lunes."),
    ("Construcciones Río Claro SAS", "Cliente principal: Construcciones Río Claro SAS."),
    ("Marca Papel Llano", "El producto se vende con la Marca Papel Llano."),
];

fn hash(value: &str) -> Result<Digest> {
    Digest::new(digest(&value)).map_err(Error::internal)
}

fn text(value: &str) -> Result<DocumentText> {
    let name = |prefix: &str| Identifier::new(format!("{prefix}-{}", &digest(&value)[..16]));
    Ok(DocumentText {
        extraction_id: name("extraction").map_err(Error::internal)?,
        extraction_revision: 1,
        extraction_sha256: hash(value)?,
        document_id: name("document").map_err(Error::internal)?,
        document_revision: 1,
        document_sha256: hash("documento de muestra")?,
    })
}

pub fn quotes() -> Result<Vec<(DocumentText, String)>> {
    READ.iter().map(|(value, _)| Ok((text(value)?, (*value).to_owned()))).collect()
}

pub fn find(_: &Revision, wanted: &DocumentText) -> Result<Resolved> {
    for (value, quote) in READ {
        if text(value)? != *wanted {
            continue;
        }
        return Ok(Resolved {
            bound: Bound {
                selection: Citation::Document(wanted.clone()),
                provenance: Provenance::Counterparty,
                processing: "extracted_value".into(),
                source_identity: wanted.document_id.to_string(),
                source_revision: wanted.document_revision.to_string(),
                artifact_sha256: wanted.document_sha256.clone(),
                locator: None,
                extraction_review: Some(ExtractionReview::Accepted),
                quote_sha256: hash(quote)?,
            },
            quote: quote.to_owned(),
            value: value.to_owned(),
        });
    }
    Err(citation::invalid())
}
