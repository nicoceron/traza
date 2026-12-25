//! The tables Traza would keep in full, first the ones that serve who sells to the State.
//! The Atlas already says how each one would be brought and what stays out.

use traza_atlas::{plan::Plan, source, table::Reading, terms::Terms};
use traza_kit::Result;
use traza_net::lake::{Kind, Order, Part};

pub struct Group {
    /// How it is called in the command line.
    pub name: &'static str,
    /// What people can do with these tables.
    pub serves: &'static str,
    pub tables: &'static [Wanted],
    /// What they wait for besides the permission of the owner.
    pub waits: Option<&'static str>,
}

/// A table, the columns that find one of its rows and those where people look for words.
pub struct Wanted {
    pub id: &'static str,
    finds: &'static [&'static str],
    words: &'static [&'static str],
}

const fn table(
    id: &'static str,
    finds: &'static [&'static str],
    words: &'static [&'static str],
) -> Wanted {
    Wanted { id, finds, words }
}

const OFFERS: &[&str] = &[
    "id_del_proceso_de_compra",
    "nit_del_proveedor",
    "c_digo_proveedor",
    "c_digo_entidad",
    "nit_entidad_compradora",
];
const OFFERED: &[&str] = &["nombre_proveedor", "entidad_compradora"];
const STATEMENTS: &[&str] = &["nit", "numero_radicado", "fecha_corte"];

pub const GROUPS: &[Group] = &[
    Group {
        name: "pagos",
        serves: "Saber cuánto tarda en pagar cada entidad",
        tables: &[table(
            "uymx-8p3j",
            &["id_del_contrato", "codigo_entidad", "nit_entidad", "documento_proveedor"],
            &["nombre_entidad", "nombre_proveedor"],
        )],
        waits: None,
    },
    Group {
        name: "contratos",
        serves: "Seguir un contrato después de la firma",
        tables: &[
            table(
                "jbjy-vk9h",
                &[
                    "id_contrato",
                    "proceso_de_compra",
                    "codigo_entidad",
                    "nit_entidad",
                    "documento_proveedor",
                    "codigo_proveedor",
                    "codigo_de_categoria_principal",
                    "fecha_de_firma",
                    "departamento",
                ],
                &[
                    "nombre_entidad",
                    "proveedor_adjudicado",
                    "descripcion_del_proceso",
                    "objeto_del_contrato",
                ],
            ),
            table("qmzu-gj57", &["nit", "codigo"], &["nombre"]),
            table("u8cx-r425", &["id_contrato"], &[]),
            table("u99c-7mfm", &["id_contrato"], &[]),
            table("gjp9-cutm", &["id_contrato"], &[]),
            table("mfmm-jqmq", &["identificadorcontrato"], &[]),
        ],
        waits: None,
    },
    Group {
        name: "compras",
        serves: "Encontrar qué se va a comprar y quién compite",
        tables: &[
            table(
                "p6dx-8zbt",
                &[
                    "id_del_proceso",
                    "id_del_portafolio",
                    "nit_entidad",
                    "codigo_entidad",
                    "codigo_principal_de_categoria",
                    "nit_del_proveedor_adjudicado",
                    "codigoproveedor",
                    "fecha_de_publicacion_del",
                    "estado_de_apertura_del_proceso",
                ],
                &[
                    "entidad",
                    "descripci_n_del_procedimiento",
                    "nombre_del_procedimiento",
                    "nombre_del_proveedor",
                ],
            ),
            table("wi7w-2nvm", OFFERS, OFFERED),
            table("b28v-edj8", OFFERS, OFFERED),
            table(
                "9sue-ezhx",
                &["nit_entidad", "codigo_entidad", "annio", "categorias_unspsc"],
                &["nombre_entidad", "descripcion"],
            ),
            table(
                "rgxm-mmea",
                &["nit_entidad", "nit_proveedor", "identificador_de_la_orden"],
                &["entidad", "proveedor", "items"],
            ),
            table(
                "3hdv-smhz",
                &["nit_entidad", "nit_proveedor", "orden_de_compra"],
                &["item", "entidad", "provedor"],
            ),
        ],
        waits: None,
    },
    Group {
        name: "gasto",
        serves: "Ver multas y en qué gasta cada municipio",
        tables: &[
            table("it5q-hg94", &["id_contrato", "id_proceso"], &[]),
            table("4n4q-k399", &["documento_contratista", "nit_entidad"], &["nombre_contratista"]),
            table("4f7r-epif", &["codigo_entidad", "periodo", "bpin"], &["nombre_entidad"]),
            table("5c7g-ptic", &["id_entidad", "nit"], &["razon_social", "ciudad"]),
            table(
                "uwns-mbwd",
                &["bpin", "documentoproveedor", "referenciacontrato"],
                &["nombreproyecto", "objetodelcontrato", "proveedor"],
            ),
        ],
        waits: None,
    },
    Group {
        name: "empresas",
        serves: "Conocer una empresa y sus estados financieros",
        tables: &[
            table(
                "c82u-588k",
                &["nit", "numero_identificacion", "matricula", "cod_ciiu_act_econ_pri"],
                &["razon_social", "sigla"],
            ),
            table("6hqw-m3dm", STATEMENTS, &[]),
            table("prwj-nzxa", STATEMENTS, &[]),
            table("pfdp-zks5", STATEMENTS, &[]),
            table("73dx-n59j", &["radicado"], &[]),
            table("rq4n-pzga", &["identificaci_n"], &["presunto_infractor"]),
        ],
        waits: Some("También nombran personas. Falta que un abogado diga qué se puede mostrar."),
    },
];

/// A table of the list as the Atlas knows it.
pub struct Planned {
    pub group: &'static Group,
    pub title: &'static str,
    pub table: &'static source::Table,
    pub plan: &'static Plan,
    reading: &'static Reading,
    wanted: &'static Wanted,
}

/// The whole list, in order. A table that left the catalogue is skipped.
pub fn planned() -> Result<Vec<Planned>> {
    let atlas = traza_atlas::atlas::atlas()?;
    let all = GROUPS.iter().flat_map(|group| group.tables.iter().map(move |table| (group, table)));
    Ok(all
        .filter_map(|(group, wanted)| {
            let (table, reading, plan) = atlas.table(wanted.id)?;
            let title = &atlas.entry(wanted.id)?.title;
            Some(Planned { group, title, table, plan, reading, wanted })
        })
        .collect())
}

impl Planned {
    pub fn id(&self) -> &'static str {
        self.wanted.id
    }

    /// What to ask and what to keep. `page` changes how many rows come at once.
    pub fn order(&self, page: Option<u32>) -> Order {
        let field = |at: usize| self.table.cols[at].field.clone();
        let come = |at: &usize| self.plan.columns.contains(at);
        let owned = |names: &[&str]| names.iter().map(|name| (*name).to_owned()).collect();
        let parts = self.plan.parts(self.table, self.reading).into_iter().map(|part| Part {
            columns: part.columns.into_iter().map(field).collect(),
            filter: part.filter,
            company: part.company.map(field),
        });
        Order {
            dataset: self.id().to_owned(),
            name: self.title.to_owned(),
            columns: self.plan.columns.iter().map(|at| (field(*at), self.kind(*at))).collect(),
            parts: parts.collect(),
            excluded: (0..self.table.cols.len()).filter(|at| !come(at)).map(field).collect(),
            index: owned(self.wanted.finds),
            words: owned(self.wanted.words),
            page: page.unwrap_or(self.plan.page),
            allowed: |licence| Terms::of_code(licence).sells(),
        }
    }

    fn kind(&self, at: usize) -> Kind {
        match self.table.cols[at].kind {
            source::Kind::Text | source::Kind::Link => Kind::Text,
            source::Kind::Number => Kind::Number,
            source::Kind::Date => Kind::Date,
            source::Kind::Checkbox => Kind::Flag,
            source::Kind::Point | source::Kind::Shape => Kind::Json,
        }
    }
}
