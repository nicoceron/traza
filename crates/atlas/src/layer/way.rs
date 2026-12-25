//! How a person or a program gets to a layer.

use url::{Host, Url};

use super::Link;

/// How a program or a person gets to a layer.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Way {
    pub by: By,
    pub href: String,
    /// `false` when the address only works inside the office that wrote it.
    pub public: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum By {
    /// Hands over the elements with their attributes.
    Wfs,
    /// The programming interface of a map server.
    ArcGis,
    File,
    /// Draws a picture of the map.
    Wms,
    Wmts,
    Page,
}

impl By {
    pub fn label(self) -> &'static str {
        match self {
            Self::Wfs => "Datos por WFS",
            Self::ArcGis => "Servidor de mapas",
            Self::File => "Archivo",
            Self::Wms => "Imagen por WMS",
            Self::Wmts => "Teselas por WMTS",
            Self::Page => "Página",
        }
    }

    /// Whether a program can bring the values and not only a drawing.
    pub fn hands_data(self) -> bool {
        matches!(self, Self::Wfs | Self::ArcGis | Self::File)
    }
}

pub(super) fn way(link: &Link) -> Option<Way> {
    let Link(protocol, href, _) = link;
    let url = Url::parse(href).ok()?;
    let protocol = protocol.as_deref().unwrap_or_default().to_uppercase();
    let path = url.path().to_lowercase();
    let whole = href.to_lowercase();
    let ends = |list: &[&str]| list.iter().any(|end| path.ends_with(end));
    let by = if path.ends_with("wfsserver")
        || whole.contains("service=wfs")
        || protocol.contains("WFS") && !path.ends_with("wmsserver")
    {
        By::Wfs
    } else if path.ends_with("wmsserver")
        || whole.contains("service=wms")
        || protocol.contains("WMS")
    {
        By::Wms
    } else if path.ends_with("wmtserver") || protocol.contains("WMTS") {
        By::Wmts
    } else if path.contains("/rest/services") || ends(&["mapserver", "featureserver"]) {
        By::ArcGis
    } else if ends(&[
        ".zip", ".rar", ".7z", ".shp", ".gpkg", ".gdb", ".tif", ".pdf", ".xlsx", ".csv",
    ]) || protocol.contains("DOWNLOAD")
    {
        By::File
    } else {
        By::Page
    };
    Some(Way { by, href: href.clone(), public: is_public(&url) })
}

/// Some records point to machines that only exist inside their office.
fn is_public(url: &Url) -> bool {
    match url.host() {
        Some(Host::Ipv4(ip)) => !(ip.is_private() || ip.is_loopback() || ip.is_link_local()),
        Some(Host::Domain(name)) => name != "localhost" && name.contains('.'),
        Some(Host::Ipv6(ip)) => !ip.is_loopback(),
        None => false,
    }
}
