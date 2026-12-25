use chrono::NaiveDate;
use http::Method;
use serde::Deserialize;
use serde_json::json;
use traza_kit::{Error, Limit, Page, Result, Str, cursor_decode, cursor_encode, digest, unchecked};
use traza_web::{Caller, Json, Out, Path, Query, Routes};

use super::{
    Direction, Entity, Key, Links, Relationship, Summary, Wanted, entities, entity, find, links,
};
use crate::portal::renamed;

pub fn routes() -> Routes {
    const ENTITY: &str = "/v1/entities/{entity_id}";
    Routes::new()
        .api(Method::GET, "/v1/entities", "entities.search", search)
        .api(Method::GET, ENTITY, "entities.get", get)
        .api(
            Method::GET,
            &format!("{ENTITY}/relationships"),
            "entities.relationships",
            relationships,
        )
}

/// A source failure with the code of these operations.
fn unread(error: Error) -> Error {
    renamed(error, "ENTITY_READS_DISABLED", "ENTITY")
}

/// Part of a list that is already whole and in order.
pub struct Window {
    start: usize,
    size: usize,
    /// Question the cursors belong to.
    scope: String,
}

impl Window {
    fn new(question: &serde_json::Value, cursor: Option<&str>, size: usize) -> Result<Self> {
        let scope = format!("entities:{}", digest(question));
        let place = cursor_decode(cursor, &scope)?.map(|place| match &place[..] {
            [start] => start.parse::<usize>().ok(),
            _ => None,
        });
        let start = place.map_or(Some(0), |start| start).ok_or_else(|| {
            Error::invalid("CURSOR_INVALID", "La página solicitada no es válida.")
        })?;
        Ok(Self { start, size, scope })
    }

    /// The part of a list in this window, and the cursor of the next one.
    pub fn cut<T>(&self, all: Vec<T>) -> Page<T> {
        let end = self.start.saturating_add(self.size);
        let more = all.len() > end;
        Page {
            items: all.into_iter().skip(self.start).take(self.size).collect(),
            next_cursor: more.then(|| cursor_encode(&self.scope, &[end.to_string()])),
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Search {
    query: Str<1, 500>,
    #[serde(default)]
    entity_types: Vec<String>,
    identifier_scheme: Option<String>,
    #[serde(default)]
    statuses: Vec<String>,
    #[serde(default)]
    limit: Limit<50, 100>,
    cursor: Option<String>,
}
unchecked!(Search);

async fn search(caller: Caller, Query(query): Query<Search>) -> Out<Json<Page<Summary>>> {
    caller.require("entity:read")?;
    let question =
        json!([query.query, query.entity_types, query.identifier_scheme, query.statuses,]);
    let window = Window::new(&question, query.cursor.as_deref(), *query.limit)?;
    let wanted = Wanted {
        query: query.query,
        entity_types: query.entity_types,
        identifier_scheme: query.identifier_scheme,
        statuses: query.statuses,
    };
    let page = window.cut(find(&caller.app, &wanted).await.map_err(unread)?);
    let mut found = entities(&caller.app, &page.items).await.map_err(unread)?;
    let items = page.items.iter().filter_map(|key| Some(found.remove(key)?.summary)).collect();
    Ok(Json(Page { items, next_cursor: page.next_cursor }))
}

async fn get(caller: Caller, Path(id): Path<String>) -> Out<Json<Entity>> {
    caller.require("entity:read")?;
    let key = Key::read(&caller.app, &id).await?;
    Ok(Json(entity(&caller.app, &key).await.map_err(unread)?))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Related {
    #[serde(default)]
    relationship_types: Vec<String>,
    direction: Option<Direction>,
    as_of: Option<NaiveDate>,
    #[serde(default)]
    limit: Limit<50, 100>,
    cursor: Option<String>,
}
unchecked!(Related);

async fn relationships(
    caller: Caller,
    Path(id): Path<String>,
    Query(query): Query<Related>,
) -> Out<Json<Page<Relationship>>> {
    caller.require("entity:read")?;
    let direction = query.direction.unwrap_or(Direction::Both);
    let question = json!([id, query.relationship_types, direction, query.as_of]);
    let window = Window::new(&question, query.cursor.as_deref(), *query.limit)?;
    let key = Key::read(&caller.app, &id).await?;
    entity(&caller.app, &key).await.map_err(unread)?;
    let wanted = Links { types: query.relationship_types, direction, as_of: query.as_of };
    Ok(Json(links(&caller.app, &key, &wanted, &window).await.map_err(unread)?))
}
