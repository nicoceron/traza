//! Portals of the State that keep their data outside the national catalogue, read by hand.

use traza_kit::choice;

use crate::model::{Model, Record};

choice! {
    /// How the data of a portal can leave it.
    pub enum Access {
        Api = "api" => "Interfaz para programas",
        File = "archivo" => "Archivos para descargar",
        Map = "mapa" => "Servicio de mapas",
        Query = "consulta" => "Consulta uno por uno",
        Board = "tablero" => "Tablero sin archivo",
        Paper = "documento" => "Documentos",
        List = "catalogo" => "Lista de otras fuentes",
        Closed = "restringido" => "Pide un control o un permiso",
    }
}

#[derive(Debug)]
pub struct Portal {
    /// `portal-48`
    pub id: String,
    /// Its number in the first list of sources of the project.
    pub number: u16,
    pub name: &'static str,
    pub office: &'static str,
    pub record: Option<&'static Record>,
    pub access: Access,
    pub page: &'static str,
    /// Where a program or a person gets to the data without going through the page.
    pub direct: Option<&'static str>,
    pub about: &'static str,
}

pub fn portals(model: &'static Model) -> Vec<Portal> {
    include_str!("../model/portals.txt")
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty() && !line.starts_with('#'))
        .map(|line| {
            let mut cells = line.split('|').map(str::trim);
            let mut next = || cells.next().unwrap_or_else(|| panic!("incomplete line: {line}"));
            let number = next();
            let (name, office, class, access) = (next(), next(), next(), next());
            let (page, direct, about) = (next(), next(), next());
            Portal {
                id: format!("portal-{number}"),
                number: number.parse().expect("the number of a portal"),
                name,
                office,
                record: model.record(class),
                access: Access::parse(access).unwrap_or_else(|| panic!("unknown access {access}")),
                page,
                direct: (!direct.is_empty()).then_some(direct),
                about,
            }
        })
        .collect()
}
