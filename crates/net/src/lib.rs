//! Everything that crosses the network or comes from a public source.
//!
//! [`Net`] is the only way out: it knows which hosts are allowed, how fast to go and whether
//! live queries are on. [`Lake`] answers one query language from a downloaded table or from the
//! source itself. [`Blobs`] keeps exact copies of what was read. [`Partner`] talks to the
//! services an installation is configured to use, such as its sign-in provider.

mod blobs;
mod http;
pub mod lake;
mod outbound;
mod partner;

pub use blobs::Blobs;
pub use http::{Access, Fetch, Net, NetConfig, Reply, Via};
pub use lake::{Evidence, Expr, Lake, Rec, Rows, Select};
pub use outbound::{Delivery, Document, Failure, Outbound};
pub use partner::{Answer, Content, Partner};
