//! What a question is about. Each topic is a rule over its words that somebody reviewed. A rule
//! only proposes things from the closed list, or explains why nothing there answers.

use std::sync::LazyLock;

use regex::Regex;
use serde::{Deserialize, Serialize};
use traza_kit::text::words;

use crate::capability::Want;

pub struct Topic {
    pub id: &'static str,
    pub label: &'static str,
    /// Looked for in lowercase words without accents.
    pub pattern: &'static str,
    pub wants: &'static [Want],
    /// Why nothing answers it. Empty when something does.
    pub reason: &'static str,
}

pub static TOPICS: [Topic; 14] = [
    Topic {
        id: "company",
        label: "Una empresa",
        pattern: r"\b(empresa|compania|proveedor|contraparte|sociedad|razon social|nit\b|organizacion)",
        wants: &[Want::Directory],
        reason: "",
    },
    Topic {
        id: "screening",
        label: "Sanciones y listas oficiales",
        pattern: r"\b(sancion|multa|inhabilit|confia|clinton|listas? (restrictiva|negra|oficial)|ofac|onu\b|naciones unidas|terroris|lavado|debida diligencia|screening)",
        wants: &[Want::Screening],
        reason: "",
    },
    Topic {
        id: "public_procurement",
        label: "Compras públicas",
        pattern: r"\b(compras? publicas?|contrat|licitac|secop|plan anual|paa\b|entidad(es)? (publica|estatal)|comprador|compras? (del|el) estado|estado compra|vend\w+ (algo )?al (estado|gobierno))",
        wants: &[Want::Purchases, Want::Methods, Want::Sectors],
        reason: "",
    },
    Topic {
        id: "agriculture",
        label: "Agricultura",
        pattern: r"\b(agricol|cultivo|cosecha|agro)",
        wants: &[Want::Crops],
        reason: "",
    },
    Topic {
        id: "tourism",
        label: "Turismo",
        pattern: r"\b(turis|hotel|rnt\b)",
        wants: &[Want::Tourism],
        reason: "",
    },
    Topic {
        id: "digital",
        label: "Internet e inteligencia artificial",
        pattern: r"\b(internet|digital|conectividad|inteligencia artificial|ia\b)",
        wants: &[Want::Survey],
        reason: "",
    },
    Topic {
        id: "comparison",
        label: "Comparar lugares",
        pattern: r"\b(compar|versus|frente a|diferencia entre)",
        wants: &[Want::Comparison],
        reason: "",
    },
    Topic {
        id: "unit_prices",
        label: "Precios o el proveedor más barato",
        pattern: r"\b(precio|barat|costo unitario|tarifa|cotizac)",
        wants: &[],
        reason: "Las fuentes públicas no escriben igual la cantidad, la unidad ni las condiciones, así que comparar precios unitarios engañaría.",
    },
    Topic {
        id: "forecast",
        label: "Pronósticos",
        pattern: r"\b(pronostic|predic|proyecc|crecera|futur|probabilidad)",
        wants: &[],
        reason: "Traza no calcula probabilidades ni predice quién va a ganar.",
    },
    Topic {
        id: "ownership",
        label: "Dueños de una empresa",
        pattern: r"\b(beneficiario final|beneficiarios finales|accionista|propietari|dueno|socios\b)",
        wants: &[],
        reason: "Ninguna fuente pública conectada dice quiénes son los dueños ni los beneficiarios finales. En un caso puedes pedirle la declaración a la empresa.",
    },
    Topic {
        id: "legal_media",
        label: "Procesos judiciales, cargos públicos o noticias",
        pattern: r"\b(judicial|demanda judicial|penal\b|pep\b|peps\b|medios adversos|noticias|prensa)",
        wants: &[],
        reason: "Traza no consulta procesos judiciales, cargos públicos ni noticias. Que no salgan aquí no significa que no existan.",
    },
    Topic {
        id: "financials",
        label: "Estados financieros o ventas",
        pattern: r"\b(ingresos|utilidad|estados financieros|estado financiero|balance|rentabil|ventas\b)",
        wants: &[],
        reason: "Una investigación no lee estados financieros. La página de cada empresa muestra las cifras que publica Supersociedades de las 10.000 más grandes.",
    },
    Topic {
        id: "market_total",
        label: "Tamaño del mercado",
        pattern: r"\b(tamano de mercado|tamano del mercado|demanda total|participacion de mercado|market share)",
        wants: &[],
        reason: "Sumar registros de fuentes distintas no da el tamaño de un mercado.",
    },
    Topic {
        id: "natural_person",
        label: "Personas",
        pattern: r"\b(persona natural|personas naturales|cedula|direccion de casa|telefono personal|correo personal)",
        wants: &[],
        reason: "Traza no busca personas. Solo empresas y entidades.",
    },
];

static RULES: LazyLock<Vec<Regex>> = LazyLock::new(|| {
    TOPICS.iter().map(|topic| Regex::new(topic.pattern).expect("a reviewed pattern")).collect()
});

/// A topic and the words that gave it away.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Match {
    pub topic_id: String,
    pub label: String,
    pub matched_text: String,
}

/// Every topic of a question, in the order it names them.
pub fn of(question: &str) -> Vec<(&'static Topic, Match)> {
    let words = words(question).join(" ");
    let mut found: Vec<_> = TOPICS
        .iter()
        .zip(RULES.iter())
        .filter_map(|(topic, rule)| Some((topic, rule.find(&words)?)))
        .collect();
    found.sort_by_key(|(_, words)| words.start());
    let matched = |(topic, words): (&'static Topic, regex::Match)| {
        let matched_text = words.as_str().to_owned();
        (topic, Match { topic_id: topic.id.into(), label: topic.label.into(), matched_text })
    };
    found.into_iter().map(matched).collect()
}
