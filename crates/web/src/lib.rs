//! The web platform every slice builds on: application handle, request extractors, faults,
//! route registration, request boundary and the design system.

mod app;
pub mod assets;
mod boundary;
mod extract;
mod failures;
mod fault;
mod flash;
mod follow;
mod going;
mod jobs;
mod keeper;
pub mod limits;
mod reply;
mod routes;
pub mod ui;
mod welcome;
mod within;

pub use app::{
    App, Config, Finder, Gate, Hit, Hits, Job, MCP, Mode, News, Req, Shared, Through, Via, Viewer,
    viewer,
};
pub use axum::{self, extract::Path, response::Response};
pub use boundary::{forms_to, serve};
pub use extract::{Body, Caller, Form, Json, Key, Query, Upload, UploadField};
pub use failures::{Failure, Failures};
pub use fault::{Fault, Out};
pub use flash::{Flash, SESSION_COOKIES, cookie, moved, redirect, redirect_with};
pub use follow::{Follower, Topic, follow};
pub use keeper::{Keeper, Keepsake, Listing, Obstacle};
pub use maud::{Html, ToHtml, html};
pub use reply::{Accepted, Created};
pub use routes::{Operation, Routes};
pub use ui::Page;
pub use welcome::Welcome;
pub use within::on_paper;
