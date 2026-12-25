//! The tables Traza would keep in full, first the ones that serve who sells to the State.
//! The Atlas already says how each one would be brought and what stays out.

use traza_atlas::{plan::Plan, source::Table};
use traza_kit::Result;

pub struct Group {
    /// What people can do with these tables.
    pub serves: &'static str,
    pub tables: &'static [&'static str],
    /// What they wait for besides the permission of the owner.
    pub waits: Option<&'static str>,
}

pub const GROUPS: &[Group] = &[
    Group {
        serves: "Saber cuánto tarda en pagar cada entidad",
        tables: &["uymx-8p3j"],
        waits: None,
    },
    Group {
        serves: "Seguir un contrato después de la firma",
        tables: &[
            "jbjy-vk9h",
            "qmzu-gj57",
            "cb9c-h8sn",
            "u99c-7mfm",
            "gjp9-cutm",
            "mfmm-jqmq",
            "ibyt-yi2f",
        ],
        waits: None,
    },
    Group {
        serves: "Encontrar qué se va a comprar y quién compite",
        tables: &["p6dx-8zbt", "wi7w-2nvm", "b28v-edj8", "9sue-ezhx", "rgxm-mmea", "3hdv-smhz"],
        waits: None,
    },
    Group {
        serves: "Ver multas y en qué gasta cada municipio",
        tables: &["it5q-hg94", "4n4q-k399", "4f7r-epif", "uwns-mbwd"],
        waits: None,
    },
    Group {
        serves: "Conocer una empresa y sus estados financieros",
        tables: &["c82u-588k", "6hqw-m3dm", "prwj-nzxa", "pfdp-zks5", "73dx-n59j", "rq4n-pzga"],
        waits: Some("También nombran personas. Falta que un abogado diga qué se puede mostrar."),
    },
];

/// A table of the list as the Atlas knows it.
pub struct Planned {
    pub group: &'static Group,
    pub title: &'static str,
    pub table: &'static Table,
    pub plan: &'static Plan,
}

/// The whole list, in order. A table that left the catalogue is skipped.
pub fn planned() -> Result<Vec<Planned>> {
    let atlas = traza_atlas::atlas::atlas()?;
    let all = GROUPS.iter().flat_map(|group| group.tables.iter().map(move |id| (group, *id)));
    Ok(all
        .filter_map(|(group, id)| {
            let (table, _, plan) = atlas.table(id)?;
            Some(Planned { group, title: &atlas.entry(id)?.title, table, plan })
        })
        .collect())
}
