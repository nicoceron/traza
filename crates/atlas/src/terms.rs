//! What the publisher lets others do with its data. It decides what can go into something that is
//! sold, so nothing is assumed: a source that does not say so counts as unstated.

use traza_kit::text::fold;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Terms {
    /// Public domain, or a declared absence of limits.
    Free,
    /// Citing the source is enough.
    Attribution,
    /// Citing the source and keeping the same licence in what derives from it.
    ShareAlike,
    /// It can be shown and cited, not transformed and published again.
    NoDerivatives,
    NonCommercial,
    /// Only with written permission of its owner.
    Permission,
    /// The office keeps it for its own work.
    Internal,
    Unstated,
}

impl Terms {
    pub const ALL: [Self; 8] = [
        Self::Free,
        Self::Attribution,
        Self::ShareAlike,
        Self::NoDerivatives,
        Self::NonCommercial,
        Self::Permission,
        Self::Internal,
        Self::Unstated,
    ];

    /// The licence that a table of the national portal declares.
    pub fn of_table(license: Option<&str>) -> Self {
        let Some(name) = license.map(fold) else { return Self::Unstated };
        let has = |mark: &str| name.contains(mark);
        if has("nonderiv") || has("no deriv") || has("-nd") {
            Self::NoDerivatives
        } else if has("noncommercial") || has("non-commercial") || has("-nc") {
            Self::NonCommercial
        } else if has("share alike") || has("sharealike") || has("compartir") {
            Self::ShareAlike
        } else if has("public domain") || has("dominio publico") || has("cc0") {
            Self::Free
        } else if has("attribution") || has("reconocimiento") || has("atribucion") {
            Self::Attribution
        } else {
            Self::Unstated
        }
    }

    /// The licence that the portal declares for a table today, by its code, such as `CC_40_BY_SA`.
    pub fn of_code(code: Option<&str>) -> Self {
        let code = code.unwrap_or_default();
        let has = |mark: &str| code.split('_').any(|part| part == mark);
        if has("ND") {
            Self::NoDerivatives
        } else if has("NC") {
            Self::NonCommercial
        } else if has("SA") || has("ODBL") {
            Self::ShareAlike
        } else if has("CC0") || has("DOMAIN") {
            Self::Free
        } else if has("BY") {
            Self::Attribution
        } else {
            Self::Unstated
        }
    }

    /// The strictest of the texts that a geographic record declares as limits.
    pub fn of_texts<'a>(texts: impl Iterator<Item = &'a str>) -> Self {
        texts.map(Self::of_text).max_by_key(|terms| terms.strictness()).unwrap_or(Self::Unstated)
    }

    fn of_text(text: &str) -> Self {
        let text = fold(text);
        let has = |mark: &str| text.contains(mark);
        if has("consulta interna") || has("uso exclusivo") || has("reserva militar") {
            Self::Internal
        } else if has("no puede ser utilizado para comercializacion")
            || has("fines no comerciales")
            || has("sea con propositos comerciales")
        {
            Self::NonCommercial
        } else if has("sin previa autorizacion")
            || has("derechos reservados")
            || has("prohibida su reproduccion")
            || has("politica del guardian")
            || has("licencia de uso a la corporacion")
            || text.trim() == "copyright"
        {
            Self::Permission
        } else if has("by-nd") {
            Self::NoDerivatives
        } else if has("compartir") || has("sharealike") {
            Self::ShareAlike
        } else if has("no restringida")
            || has("sin limitaciones")
            || has("no tiene limitaciones")
            || has("no limitations")
            || has("sin restriccion")
            || has("no exiten restricciones")
        {
            Self::Free
        } else {
            Self::Unstated
        }
    }

    fn strictness(self) -> u8 {
        match self {
            Self::Unstated => 0,
            Self::Free => 1,
            Self::Attribution => 2,
            Self::ShareAlike => 3,
            Self::NoDerivatives => 4,
            Self::NonCommercial => 5,
            Self::Permission => 6,
            Self::Internal => 7,
        }
    }

    pub fn id(self) -> &'static str {
        match self {
            Self::Free => "libre",
            Self::Attribution => "cita",
            Self::ShareAlike => "compartir-igual",
            Self::NoDerivatives => "sin-derivados",
            Self::NonCommercial => "no-comercial",
            Self::Permission => "con-permiso",
            Self::Internal => "interno",
            Self::Unstated => "sin-declarar",
        }
    }

    pub fn label(self) -> &'static str {
        match self {
            Self::Free => "Sin restricciones",
            Self::Attribution => "Citar la fuente",
            Self::ShareAlike => "Citar y compartir igual",
            Self::NoDerivatives => "Sin derivados",
            Self::NonCommercial => "No comercial",
            Self::Permission => "Con permiso escrito",
            Self::Internal => "Uso interno de la entidad",
            Self::Unstated => "Sin licencia declarada",
        }
    }

    /// Whether it can be part of something people pay for.
    pub fn in_a_paid_product(self) -> &'static str {
        match self {
            Self::Free => "Se puede usar en un producto pago.",
            Self::Attribution => "Se puede usar en un producto pago si se cita la fuente.",
            Self::ShareAlike => {
                "Se puede usar en un producto pago si se cita la fuente y lo que se derive de los \
                 datos conserva la misma licencia."
            }
            Self::NoDerivatives => {
                "Se puede mostrar y citar. No se puede transformar y volver a publicar."
            }
            Self::NonCommercial => "No se puede usar en un producto pago sin un permiso aparte.",
            Self::Permission => "Solo se puede usar con permiso escrito de su titular.",
            Self::Internal => "La entidad lo reserva para su propio trabajo.",
            Self::Unstated => {
                "Su publicador no declara una licencia. Hay que preguntarle antes de venderlo."
            }
        }
    }

    /// Whether a paid product can use it without asking anyone.
    pub fn sells(self) -> bool {
        matches!(self, Self::Free | Self::Attribution | Self::ShareAlike)
    }
}
