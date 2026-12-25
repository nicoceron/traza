//! Accents of Spanish words that a source wrote in capitals and without them, as most public
//! records do. Only words that never go without one are here: `publico` in the name of a project
//! is always `público`, but `esta` could be right as it is.

use std::{collections::HashMap, sync::LazyLock};

use crate::text::fold;

/// Endings that carry an accent in every word that has them, like `educación` or `tecnología`.
const ENDINGS: [(&str, &str); 10] = [
    ("cion", "ción"),
    ("sion", "sión"),
    ("xion", "xión"),
    ("stion", "stión"),
    ("gion", "gión"),
    ("nion", "nión"),
    ("logia", "logía"),
    ("grafia", "grafía"),
    ("metria", "metría"),
    ("nomia", "nomía"),
];

/// Words that no rule finds. Those that end in a vowel serve for their plural too.
const WORDS: &str = "\
    ábrego además aéreo ágil agrícola agustín alcaldía alegría álgebra algodón algún alméciga \
    ámbito andrés ángel anónima anónimo apartadó aquí árbol árboles área artículo asesoría así \
    atún auditoría autónoma autónomo avícola azúcar balcón belén bogotá boletín bolívar boyacá \
    café cajicá cálculo cámara camión cáncer cañón capitán capítulo caquetá carácter cárcel \
    cartón cátedra categoría cédula cereté césar césped chía chocó ciudadanía código colofón \
    comisaría compañía común cóndor consultoría contaduría contraloría cónyuge corazón córdoba \
    crédito cúcuta currículo débito décimo déficit demás depósito desempeño después detrás día \
    díaz difícil diócesis dólar ebanistería energía época estándar estándares estéril estímulo \
    exámenes éxito facatativá fácil fátima fértil fórmula frágil fusagasugá fútbol ganadería \
    garantía garcía género gómez gonzález guainía guía hábitat hélice hernández héroe híbrido \
    hígado hipódromo ibagué idónea idóneo imágenes índice indígena inés ingeniería inglés \
    interés interventoría itagüí jamás jamundí jardín jardinería jesús jiménez joaquín josé \
    jóvenes kilómetro lácteo lámina latín líder líderes límite línea líquido lópez lucía maíz \
    máquina maría martín martínez más matrícula máximo mayoría medellín méndez mérito millón \
    minería mínimo mompós montaña montelíbano montería móvil móviles múltiple muñoz nariño \
    narváez nicolás niña niñez ningún niño nómina núcleo número núñez océano óptimo órdenes \
    órgano orígenes óseo oxígeno página panadería papelería parámetro párvulo pastelería paúl \
    pequeña pequeño pérdida pérez perímetro personería petróleo plátano policía póliza pólvora \
    popayán porcícola préstamo procuraduría propósito próximo quindío ramírez ramón raúl regalía \
    régimen río rodríguez sahagún salomé sánchez santafé saúl sebastián secretaría según señora \
    séptimo símbolo simón sofía sólido subterráneo también telefonía teléfono término tesorería \
    título tomás tórax trámite tránsito través tubería tuluá túnel túquerres turbaná último \
    últimos útil útiles válvula vásquez vaupés veeduría vehículo vélez vía víctima vínculo \
    víveres volúmenes zipaquirá zócalo";

/// Verbs and nouns that end like `pública` and are said another way.
const PLAIN: &str = "abanico aplica borrico comunica dedica explica implica indica perico \
    predica radica replica rubrica ubica villancico";

/// By the word without accents.
static KNOWN: LazyLock<HashMap<String, &str>> =
    LazyLock::new(|| WORDS.split_whitespace().map(|word| (fold(word), word)).collect());

/// A word without what surrounds it: `(EDUCACION),` is `(`, `EDUCACION` and `),`.
pub fn bare(word: &str) -> (&str, &str, &str) {
    let inner = word.trim_start_matches(|c: char| !c.is_alphanumeric());
    let (before, _) = word.split_at(word.len() - inner.len());
    let middle = inner.trim_end_matches(|c: char| !c.is_alphanumeric());
    (before, middle, &inner[middle.len()..])
}

/// A word in small letters, with the accent that it needs: `EDUCACION` becomes `educación`.
/// What surrounds it stays.
pub fn accented(word: &str) -> String {
    let (before, middle, after) = bare(word);
    format!("{before}{}{after}", spelled(middle))
}

fn spelled(word: &str) -> String {
    let word = word.to_lowercase();
    if !word.chars().all(|c| c.is_ascii_lowercase() || c == 'ñ') {
        return word;
    }
    let plain = fold(&word);
    if let Some(right) = KNOWN.get(&plain) {
        return (*right).to_owned();
    }
    if let Some(one) = plain.strip_suffix('s').filter(|one| one.ends_with(['a', 'e', 'o']))
        && let Some(right) = KNOWN.get(one)
    {
        return format!("{right}s");
    }
    let (one, plural) = match word.strip_suffix("as") {
        Some(root) => (format!("{root}a"), "s"),
        None => (word.clone(), ""),
    };
    let ending = ENDINGS.iter().find_map(|(plain, right)| {
        let root = one.strip_suffix(plain).filter(|root| !root.is_empty())?;
        Some(format!("{root}{right}{plural}"))
    });
    ending.or_else(|| stressed_before_ic(&word)).unwrap_or(word)
}

/// `publica`, `tecnicos` and the like are stressed on the vowel before that ending.
fn stressed_before_ic(word: &str) -> Option<String> {
    let one = word.strip_suffix('s').unwrap_or(word);
    let root = one.strip_suffix("ico").or_else(|| one.strip_suffix("ica"))?;
    let verb = root.ends_with("if") && one.ends_with('a') && !matches!(root, "especif" | "cientif");
    if verb || root.ends_with(vowel) || PLAIN.split_whitespace().any(|plain| plain == one) {
        return None;
    }
    let mut at = root.rfind(vowel)?;
    // In `terapeutico` the strong vowel of the pair takes it.
    if root[at..].starts_with(['i', 'u']) && root[..at].ends_with(['a', 'e', 'o']) {
        at -= 1;
    }
    let right = match &root[at..=at] {
        "a" => 'á',
        "e" => 'é',
        "i" => 'í',
        "o" => 'ó',
        _ => 'ú',
    };
    Some(format!("{}{right}{}{}", &root[..at], &root[at + 1..], &word[root.len()..]))
}

fn vowel(c: char) -> bool {
    matches!(c, 'a' | 'e' | 'i' | 'o' | 'u')
}
