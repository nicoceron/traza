//! Turns a page of Traza into a file that opens by itself: nothing to press, nothing to run, and
//! links that lead to the other files of the copy.

use std::{cell::RefCell, collections::BTreeSet};

use lol_html::{HandlerResult, RewriteStrSettings, element, html_content::Element, rewrite_str};
use traza_kit::{Error, Result};
use url::Url;

use crate::{
    COVER, LOOKS,
    place::{Address, Inside, Leads, Shelf, between},
};

/// What only works inside of Traza.
const GONE: &str = "form, script, dialog, button, template, .menu, .chips, .filters, \
link[rel=icon], link[rel=manifest], link[rel=preload]";

/// What one page asked for.
#[derive(Default)]
pub struct Found {
    /// Pages and files of the copy that it links to.
    pub links: Vec<Address>,
    /// Style sheets that it is drawn with.
    pub looks: BTreeSet<String>,
}

/// An address as the page means it, without the escapes of HTML.
fn written(el: &Element, name: &str) -> String {
    el.get_attribute(name).unwrap_or_default().replace("&amp;", "&")
}

/// Rewrites the page at `address`, which goes at `place`.
pub fn rewrite(
    html: &str,
    address: &Address,
    place: &str,
    shelf: &mut Shelf,
    origin: &Url,
    keeps: &dyn Fn(&str) -> bool,
) -> Result<(String, Found)> {
    let found = RefCell::new(Found::default());
    let shelf = RefCell::new(shelf);
    let link = |el: &mut Element| -> HandlerResult {
        // A link that was written for the copy, not for Traza.
        if el.has_attribute("data-copy") {
            el.remove_attribute("data-copy");
            return Ok(());
        }
        let Leads::Inside(Inside { to, part, more }) = address.leads(&written(el, "href"), origin)
        else {
            return Ok(());
        };
        let class = el.get_attribute("class").unwrap_or_default();
        let button = class.split_ascii_whitespace().any(|name| name == "btn");
        // The part of a page that is open stays marked among the others.
        let again = to == *address && part.is_none() && !el.has_attribute("aria-current");
        if to.path == "/" {
            el.set_attribute("href", &between(place, COVER))?;
        } else if !keeps(&to.path) || button && more || again {
            // It leads to what this copy does not have, or it would do something there.
            if button { el.remove() } else { el.remove_and_keep_content() }
        } else {
            let mut link = between(place, &shelf.borrow_mut().place(&to));
            if let Some(part) = part {
                link.push('#');
                link.push_str(&part);
            }
            el.set_attribute("href", &link)?;
            found.borrow_mut().links.push(to);
        }
        Ok(())
    };
    let image = |el: &mut Element| -> HandlerResult {
        let Leads::Inside(Inside { to, .. }) = address.leads(&written(el, "src"), origin) else {
            return Ok(());
        };
        if keeps(&to.path) {
            el.set_attribute("src", &between(place, &shelf.borrow_mut().place(&to)))?;
            found.borrow_mut().links.push(to);
        } else {
            el.remove();
        }
        Ok(())
    };
    let look = |el: &mut Element| -> HandlerResult {
        let href = el.get_attribute("href").unwrap_or_default();
        let name = href.rsplit('/').next().unwrap_or_default().to_owned();
        el.set_attribute("href", &between(place, &format!("{LOOKS}/{name}")))?;
        found.borrow_mut().looks.insert(name);
        Ok(())
    };
    let settings = RewriteStrSettings::new()
        .append_element_content_handler(element!(GONE, |el| {
            el.remove();
            Ok(())
        }))
        .append_element_content_handler(element!("a[href]", link))
        .append_element_content_handler(element!("img[src]", image))
        .append_element_content_handler(element!("link[rel=stylesheet]", look));
    let html = rewrite_str(html, settings).map_err(Error::internal)?;
    Ok((html, found.into_inner()))
}
