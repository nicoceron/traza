//! Questions to begin with, for whoever has not written one yet.

use super::tables::Table;

struct Idea {
    title: &'static str,
    /// The table it reads, by its code in the portal, and the columns that it needs.
    table: &'static str,
    columns: &'static [&'static str],
    /// `{table}` is where the name of the table goes.
    sql: &'static str,
}

const CONTRACTS: &str = "jbjy-vk9h";
const IDEAS: [Idea; 3] = [
    Idea {
        title: "Cuánto ha contratado cada entidad",
        table: CONTRACTS,
        columns: &["nombre_entidad", "valor_del_contrato"],
        sql: "SELECT nombre_entidad,\n       count(*) AS contratos,\n       \
              sum(valor_del_contrato) AS total\nFROM {table}\nGROUP BY nombre_entidad\n\
              ORDER BY total DESC\nLIMIT 50",
    },
    Idea {
        title: "Las empresas con más contratos en un departamento",
        table: CONTRACTS,
        columns: &[
            "documento_proveedor",
            "proveedor_adjudicado",
            "valor_del_contrato",
            "departamento",
        ],
        sql: "SELECT nit(documento_proveedor) AS nit,\n       \
              max(proveedor_adjudicado) AS empresa,\n       count(*) AS contratos,\n       \
              sum(valor_del_contrato) AS total\nFROM {table}\n\
              WHERE departamento = :departamento\nGROUP BY 1\nORDER BY total DESC\nLIMIT 50",
    },
    Idea {
        title: "Cuánto vale cada tipo de contrato, el de la mitad y los más altos",
        table: CONTRACTS,
        columns: &["tipo_de_contrato", "valor_del_contrato"],
        sql: "SELECT tipo_de_contrato,\n       count(*) AS contratos,\n       \
              median(valor_del_contrato) AS mitad,\n       \
              percentile(valor_del_contrato, 90) AS altos\nFROM {table}\n\
              GROUP BY tipo_de_contrato\nORDER BY contratos DESC",
    },
];

/// The ones that these tables can answer, each with its text.
pub fn ideas(tables: &[Table]) -> Vec<(&'static str, String)> {
    let ready = |idea: &Idea| {
        let table = tables.iter().find(|table| table.dataset() == idea.table)?;
        let has = |name: &&str| table.columns.iter().any(|column| column.name == *name);
        idea.columns.iter().all(has).then(|| (idea.title, idea.sql.replace("{table}", &table.name)))
    };
    IDEAS.iter().filter_map(ready).collect()
}
