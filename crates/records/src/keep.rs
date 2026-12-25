//! What leaves with a workspace: its files as they arrived, what the team read in them, and what
//! the other companies answered.

use traza_cases::keep::shown;
use traza_db::{Names, Tx};
use traza_kit::{Result, time};
use traza_web::{App, Keeper, Keepsake, Listing};

use crate::{
    Records,
    declaration::{self, Declaration},
    document::{self, DocumentView, Quarantine},
    extraction::{self, ExtractionView},
    files::key_part,
    request::{self, RequestView},
    ui::href,
};

const DOCUMENT: &[&str] = &[
    "Caso",
    "Documento",
    "De dónde viene",
    "Subido el",
    "Lo subió",
    "Estado",
    "Tamaño en bytes",
    "Huella SHA-256",
];
const VALUE: &[&str] =
    &["Caso", "Dato", "Valor", "Frase", "Documento", "Página", "Revisión", "Lo anotó"];
const HOLDING: &[&str] = &[
    "Caso",
    "Empresa",
    "A la fecha del",
    "Quién lo dice",
    "Dueño",
    "Identificación",
    "Dueño de",
    "Porcentaje",
    "Qué mide",
    "Directa",
    "Revisión",
];
const REQUEST: &[&str] = &[
    "Caso",
    "Formulario",
    "Empresa",
    "Persona",
    "Estado",
    "Pedida el",
    "Vence el",
    "Respondida el",
];

pub(crate) struct Kept;

impl Keeper for Kept {
    fn names(&self, _app: &App, tx: &Tx) -> Result<Vec<Keepsake>> {
        let mut names = Vec::new();
        for (case, _) in shown(tx)? {
            for view in ours(tx, &case)? {
                names.extend(paper(&case, &view));
            }
            names.extend(extraction::of_case(tx, &case)?.iter().map(|view| {
                let item = &view.extraction;
                let place = href(&case, &format!("valores/{}", item.extraction_id));
                Keepsake::page(place, item.label.as_str())
            }));
            names.extend(declaration::of_case(tx, &case)?.iter().map(|item| {
                let place = href(&case, &format!("duenos/{}", item.declaration_id));
                Keepsake::page(place, format!("Dueños de {}", item.content.subject_name))
            }));
            names.extend(request::of_case(tx, &case)?.iter().map(|view| {
                let item = &view.request;
                let place = href(&case, &format!("solicitudes/{}", item.request_id));
                let company = &item.recipient.organization;
                Keepsake::page(place, format!("{company}, {}", item.template_name))
            }));
        }
        let forms: Vec<(String, String)> = tx.all(
            "SELECT template_id, payload_json ->> '$.content.name' FROM kyb_template_revision
             WHERE tenant_id = ? AND status = 'published'
             GROUP BY template_id HAVING revision = max(revision)",
            [tx.tenant()?],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )?;
        let forms = forms.into_iter();
        names.extend(forms.map(|(id, name)| Keepsake::page(format!("/kyb-templates/{id}"), name)));
        Ok(names)
    }

    fn lists(&self, _app: &App, tx: &Tx) -> Result<Vec<Listing>> {
        let people = tx.names()?;
        let (mut papers, mut values, mut holdings, mut asked) =
            (Vec::new(), Vec::new(), Vec::new(), Vec::new());
        for (case, title) in shown(tx)? {
            let files = ours(tx, &case)?;
            values.extend(
                extraction::of_case(tx, &case)?
                    .iter()
                    .filter(|view| !view.erased())
                    .map(|view| value(&title, view, &files, &people)),
            );
            papers.extend(files.iter().map(|view| document(&title, view, &people)));
            for item in declaration::of_case(tx, &case)? {
                holdings.extend(owners(&title, &item));
            }
            asked.extend(request::of_case(tx, &case)?.iter().map(|view| request(&title, view)));
        }
        Ok(vec![
            Listing { name: "documentos", one: "documento", columns: DOCUMENT, rows: papers },
            Listing { name: "datos anotados", one: "dato anotado", columns: VALUE, rows: values },
            Listing {
                name: "participaciones",
                one: "participación",
                columns: HOLDING,
                rows: holdings,
            },
            Listing { name: "solicitudes", one: "solicitud", columns: REQUEST, rows: asked },
        ])
    }

    /// Every file of a workspace is in a folder that carries its name.
    fn erase(&self, app: &App, tx: &Tx) -> Result<u64> {
        let folder = format!("tenant-documents/{}", key_part(tx.tenant()?));
        app.get::<Records>().files.erase(&folder)
    }
}

/// The files of the team and those the other company already handed in.
fn ours(tx: &Tx, case: &str) -> Result<Vec<DocumentView>> {
    let mut found = Vec::new();
    for view in document::of_case(tx, case)? {
        if document::ours(tx, &view.document)? {
            found.push(view);
        }
    }
    Ok(found)
}

/// The page about a file and, when it may be opened, the file itself.
fn paper(case: &str, view: &DocumentView) -> impl Iterator<Item = Keepsake> {
    let place = href(case, &view.document.document_id);
    let title = view.title();
    let about = title.rsplit_once('.').map_or(title, |(name, _)| name);
    let open = view.document.quarantine == Quarantine::Clean;
    let file = open.then(|| Keepsake::file(format!("{place}/archivo"), title));
    std::iter::once(Keepsake::page(place, about)).chain(file)
}

fn document(case: &str, view: &DocumentView, people: &Names) -> Vec<String> {
    let item = &view.document;
    vec![
        case.into(),
        view.title().into(),
        item.origin.label().into(),
        time::moment(item.uploaded_at),
        people.of(&item.uploaded_by).into(),
        item.quarantine.label().into(),
        item.object.size_bytes.to_string(),
        item.object.sha256.to_string(),
    ]
}

fn value(case: &str, view: &ExtractionView, files: &[DocumentView], people: &Names) -> Vec<String> {
    let item = &view.extraction;
    let source = files.iter().find(|file| file.document.document_id == item.document_id);
    vec![
        case.into(),
        item.label.to_string(),
        view.value.clone().unwrap_or_default(),
        view.quote.clone().unwrap_or_default(),
        source.map(|file| file.title().to_owned()).unwrap_or_default(),
        item.locator.page_number.to_string(),
        item.review.label().into(),
        people.of(&item.recorded_by).into(),
    ]
}

fn owners(case: &str, item: &Declaration) -> Vec<Vec<String>> {
    let content = &item.content;
    let table = &content.table;
    let company = |id: Option<&str>| {
        let party = id.and_then(|id| table.party(id));
        party.map_or(content.subject_name.as_str(), |party| party.name.as_str()).to_owned()
    };
    let rows = table.holdings.iter().map(|share| {
        let holder = table.party(&share.holder);
        let number = holder.and_then(|party| {
            let (scheme, value) = (party.identifier_scheme?, party.identifier_value.as_ref()?);
            Some(format!("{} {value}", scheme.label()))
        });
        vec![
            case.into(),
            content.subject_name.to_string(),
            time::date(content.as_of),
            content.provenance.label().into(),
            holder.map(|party| party.name.to_string()).unwrap_or_default(),
            number.unwrap_or_default(),
            company(share.target.as_deref()),
            share.percentage.value().normalize().to_string(),
            share.measure.label().into(),
            share.directness.label().into(),
            item.review.label().into(),
        ]
    });
    rows.collect()
}

fn request(case: &str, view: &RequestView) -> Vec<String> {
    let item = &view.request;
    vec![
        case.into(),
        item.template_name.to_string(),
        item.recipient.organization.to_string(),
        item.recipient.name.to_string(),
        view.effective_status.label().into(),
        time::moment(item.issued_at),
        time::moment(item.expires_at),
        item.submitted_at.map(time::moment).unwrap_or_default(),
    ]
}
