//! Goes through everything that a workspace keeps and puts it in a ZIP: the pages as anybody
//! reads them in Traza, the files as they arrived, and the lists for a spreadsheet.

use std::collections::{BTreeSet, HashSet, VecDeque};

use base64::{Engine, engine::general_purpose::STANDARD};
use http::header;
use http_body_util::BodyExt;
use traza_db::Event;
use traza_kit::{Error, Result};
use traza_reports::tabular::{Cell, Sheet};
use traza_web::{Caller, Keepsake, Listing, Response, axum::body::Bytes, ui::Page};

use crate::{
    COVER, LISTS, LOOKS,
    cover::{self, Cover},
    data,
    pack::Pack,
    place::{Address, Shelf},
    rewrite::{Found, rewrite},
};

/// The letters of Traza.
const FONT: &str = "archivo.woff2";

struct Walk {
    caller: Caller,
    pack: Pack,
    shelf: Shelf,
    seen: HashSet<Address>,
    queue: VecDeque<Address>,
    looks: BTreeSet<String>,
    /// Files that could not be read, by the name they have in Traza.
    missing: Vec<String>,
}

/// What a workspace keeps, before going through it.
struct Kept {
    names: Vec<Keepsake>,
    lists: Vec<Listing>,
    hidden: i64,
}

/// Reads the names and the lists. In a big workspace that takes a while, so it is done on a
/// thread of its own.
async fn kept(caller: Caller) -> Result<Kept> {
    let work = move || {
        caller.read(|tx| {
            let (mut names, mut lists) = (Vec::new(), Vec::new());
            for keeper in caller.app.keepers() {
                names.extend(keeper.names(&caller.app, tx)?);
                lists.extend(keeper.lists(&caller.app, tx)?);
            }
            lists.retain(|list: &Listing| !list.rows.is_empty());
            Ok(Kept { names, lists, hidden: cover::hidden(tx)? })
        })
    };
    tokio::task::spawn_blocking(work).await.map_err(Error::internal)?
}

/// Writes the whole copy. It ends early, without finishing the ZIP, when nobody is receiving it.
pub async fn copy(caller: Caller, pack: Pack) -> Result<()> {
    caller.write(|tx| {
        tx.require("membership:manage")?;
        let event = Event::new("workspace.copied", "membership:manage", "tenant", tx.tenant()?);
        tx.audit(event)?;
        Ok(())
    })?;
    let Kept { names, lists, hidden } = kept(caller.clone()).await?;
    let parts = cover::used(&names);
    let mut walk = Walk {
        queue: parts.iter().map(|part| Address::new(part.path)).collect(),
        shelf: Shelf::new(names.iter().cloned()),
        seen: HashSet::new(),
        looks: BTreeSet::new(),
        missing: Vec::new(),
        caller,
        pack,
    };
    // What no page of the copy links to, such as a list that nobody uses any more.
    let mut rest = names.into_iter().map(|kept| Address::new(kept.address));
    loop {
        while let Some(address) = walk.queue.pop_front() {
            walk.visit(address).await?;
        }
        match rest.next() {
            Some(address) => walk.queue.push_back(address),
            None => break,
        }
    }
    walk.lists(&lists).await?;
    walk.data().await?;
    let page = Cover {
        workspace: &walk.caller.viewer.workspace,
        parts: &parts,
        lists: &lists,
        hidden,
        missing: &walk.missing,
    };
    walk.draw(&Address::new("/"), COVER, page.page()).await?;
    walk.dress().await?;
    walk.pack.finish().await
}

impl Walk {
    /// Copies the page or the file at an address, once, and remembers what it links to.
    async fn visit(&mut self, address: Address) -> Result<()> {
        if !self.seen.insert(address.clone()) {
            return Ok(());
        }
        let place = self.shelf.place(&address);
        let whole = self.caller.app.keeps(&address.path).unwrap_or_default();
        let answer = self.caller.app.paper(&self.caller.viewer, &address.asked(&whole)).await;
        let read = match answer {
            Ok(response) => read(response).await,
            Err(error) => Err(error),
        };
        match read {
            Ok((true, bytes)) if !self.shelf.is_file(&address) => {
                let html = String::from_utf8(bytes.into()).map_err(Error::internal)?;
                self.keep(&address, &place, &html).await
            }
            Ok((_, bytes)) if self.shelf.is_file(&address) => self.pack.file(&place, bytes).await,
            Ok(_) => Err(Error::internal(format!("{} is a file without a name", address.path))),
            Err(error) => {
                tracing::warn!(path = address.path, code = error.code(), "not in the copy");
                if self.shelf.is_file(&address) {
                    self.missing.push(place);
                    return Ok(());
                }
                self.draw(&address, &place, cover::absent(&error)).await
            }
        }
    }

    /// Writes a page that Traza has nowhere else.
    async fn draw(&mut self, address: &Address, place: &str, page: Page) -> Result<()> {
        let html = self.caller.app.drawn(&self.caller.viewer, &address.path, page).await;
        self.keep(address, place, &html).await
    }

    async fn keep(&mut self, address: &Address, place: &str, html: &str) -> Result<()> {
        let app = self.caller.app.clone();
        let keeps = |path: &str| app.keeps(path).is_some();
        let (html, Found { links, looks }) =
            rewrite(html, address, place, &mut self.shelf, &app.cfg.origin, &keeps)?;
        self.queue.extend(links.into_iter().filter(|link| !self.seen.contains(link)));
        self.looks.extend(looks);
        self.pack.file(place, html).await?;
        // Whoever is using Traza meanwhile goes first.
        tokio::task::yield_now().await;
        Ok(())
    }

    async fn lists(&mut self, lists: &[Listing]) -> Result<()> {
        if lists.is_empty() {
            return Ok(());
        }
        let sheets = lists.iter().map(|list| {
            let mut sheet = Sheet::new(list.name, list.columns.iter().copied());
            let rows = list.rows.iter();
            sheet.rows = rows.map(|row| row.iter().cloned().map(Cell::Text).collect()).collect();
            sheet
        });
        self.pack.file(LISTS, Sheet::book(&Vec::from_iter(sheets))?).await
    }

    async fn data(&mut self) -> Result<()> {
        let (app, actor, pack) =
            (self.caller.app.clone(), self.caller.actor.clone(), self.pack.clone());
        let work = tokio::task::spawn_blocking(move || data::write(&app, &actor, &pack));
        work.await.map_err(Error::internal)?
    }

    /// The style sheets that the pages are drawn with. The letters go inside, because a browser
    /// does not let a page opened from a folder read another file for them.
    async fn dress(&mut self) -> Result<()> {
        for name in std::mem::take(&mut self.looks) {
            let missing = || Error::internal(format!("there is no style sheet {name}"));
            let sheet = traza_web::assets::find(&name).ok_or_else(missing)?;
            let mut text = String::from_utf8(sheet.bytes.into()).map_err(Error::internal)?;
            if let Some(font) = traza_web::assets::find(FONT) {
                let inside = format!("data:font/woff2;base64,{}", STANDARD.encode(font.bytes));
                text = text.replace(&traza_web::assets::url(FONT), &inside);
            }
            self.pack.file(&format!("{LOOKS}/{name}"), text).await?;
        }
        Ok(())
    }
}

/// Whether an answer is a page, and what it says.
async fn read(response: Response) -> Result<(bool, Bytes)> {
    if !response.status().is_success() {
        return Err(Error::missing("NOT_KEPT", "Esa página ya no está."));
    }
    let kind = response.headers().get(header::CONTENT_TYPE);
    let page = kind.is_some_and(|kind| kind.as_bytes().starts_with(b"text/html"));
    let body = response.into_body().collect().await.map_err(Error::internal)?;
    Ok((page, body.to_bytes()))
}
