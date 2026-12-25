//! The button that follows what a page is about. Every slice draws it on its own pages, and one
//! of them keeps what each person follows.

use crate::{App, Caller, Html, html};

/// What a page is about.
#[derive(Debug, Clone, Copy)]
pub struct Topic<'a> {
    /// The kind of thing, as whoever keeps what is followed calls it.
    pub kind: &'static str,
    /// What tells it from the others of its kind.
    pub key: &'a str,
    /// How the page calls it.
    pub title: &'a str,
}

/// Whoever keeps what each person follows.
pub trait Follower: Send + Sync {
    /// The button for a page about `topic`, or nothing for somebody who cannot follow it.
    fn button(&self, caller: &Caller, topic: &Topic) -> Html;
}

struct Keeper(Box<dyn Follower>);

impl App {
    /// Lets every page offer to follow what it is about.
    #[must_use]
    pub fn follower(self, follower: impl Follower + 'static) -> Self {
        self.with(Keeper(Box::new(follower)))
    }
}

/// The button that follows `topic`, or shows that it is followed.
pub fn follow(caller: &Caller, topic: &Topic) -> Html {
    let keeper = caller.app.find::<Keeper>();
    html! { @if let Some(Keeper(follower)) = keeper { (follower.button(caller, topic)) } }
}
