//! Reads a published name as words the model knows.
//!
//! Names come from thousands of offices: `CÓD. MPIO`, `nombremunicipioatencion`, `FechaCorte`,
//! `NOMBRE O TÍTULO DE LA CATEFORÍA`. The same idea has to come out the same way.

use std::{
    collections::{HashMap, HashSet},
    sync::RwLock,
};

use traza_kit::text::fold;

/// Words that join others and carry no meaning of their own.
const JOINERS: &[&str] = &[
    "de", "del", "la", "las", "el", "los", "lo", "en", "y", "o", "u", "e", "a", "al", "por",
    "para", "con", "que", "se", "su", "sus", "un", "una", "the", "of", "segun", "como", "cual",
    "cuales", "este", "esta", "ante", "sobre", "entre", "si", "esp", "s", "ser", "fue", "es",
    "mas",
];

/// Letters and digits that form one word.
const WHOLE: &[&str] = &[
    "cie10", "pm10", "pm2", "co2", "no2", "so2", "o3", "m2", "m3", "mg/l", "ug/m3", "μg/m3",
    "g/m3", "t/ha", "ton/ha",
];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Word {
    pub text: String,
    pub plural: bool,
    pub known: bool,
}

/// Short pieces that people glue to the next word: `codmunicipio`, `subcuenca`.
const PREFIXES: &[&str] =
    &["cod", "nom", "num", "nro", "fec", "tip", "dir", "sub", "mun", "tel", "val"];

/// Short words that also end a glued name: `codigovia`, `nombrerol`.
const SHORT: &[&str] = &[
    "id", "nit", "url", "rol", "via", "fin", "cum", "eps", "ips", "ies", "mes", "ano", "web", "uso",
];

/// After "no", what is denied instead of numbered: `no oficial`, but `no contrato`.
const DENIED: &[&str] =
    &["ado", "ada", "ido", "ida", "ble", "al", "ico", "ica", "ivo", "iva", "ria", "rio"];
const NUMBERED: &[&str] = &[
    "radicado",
    "juzgado",
    "certificado",
    "medico",
    "comunicado",
    "listado",
    "municipio",
    "beneficiario",
    "formulario",
    "inventario",
    "usuario",
    "predial",
    "catastral",
    "fiscal",
];

/// Every word of the model with the ways people write it.
#[derive(Default)]
pub struct Vocabulary {
    variants: HashMap<String, String>,
    /// Words that only mean something together: `cuenta con`, `sin nombre`.
    pairs: HashMap<(String, String), String>,
    known: HashSet<String>,
    /// Correct Spanish that the model does not use. It is never corrected into something else.
    plain: HashSet<String>,
    /// Known words by their first letter, longest first, to split and to correct.
    by_letter: HashMap<char, Vec<String>>,
    /// Pieces that took work to understand. The same ones repeat in thousands of tables.
    solved: RwLock<HashMap<String, Vec<Word>>>,
}

impl Vocabulary {
    /// Learns a word only if it is not another form of one it already knows.
    pub fn learn_new(&mut self, word: &str) {
        if self.lookup(word).is_none() {
            self.learn(word);
        }
    }

    pub fn learn(&mut self, word: &str) {
        if !word.is_empty() && !is_joiner(word) {
            self.known.insert(word.to_owned());
        }
    }

    pub fn variant(&mut self, written: &str, word: &str) {
        match written.split_once('_') {
            Some((first, second)) => {
                self.pairs.insert((first.to_owned(), second.to_owned()), word.to_owned());
            }
            None => {
                self.variants.insert(written.to_owned(), word.to_owned());
            }
        }
    }

    pub fn accept(&mut self, word: &str) {
        self.plain.insert(word.to_owned());
    }

    /// Call it once after the last word.
    pub fn close(&mut self) {
        for word in &self.known {
            if let Some(first) = word.chars().next() {
                self.by_letter.entry(first).or_default().push(word.clone());
            }
        }
        for words in self.by_letter.values_mut() {
            words.sort_by(|a, b| b.len().cmp(&a.len()).then(a.cmp(b)));
        }
    }

    /// The words of a name without joiners, in order.
    pub fn read(&self, name: &str) -> Vec<Word> {
        self.explain(name).into_iter().flat_map(|(_, words)| words).collect()
    }

    /// Each piece of a name with the words it became, to review how names are read.
    pub fn explain(&self, name: &str) -> Vec<(String, Vec<Word>)> {
        let pieces = pieces(name);
        let mut list = Vec::with_capacity(pieces.len());
        let mut at = 0;
        while at < pieces.len() {
            let piece = &pieces[at];
            let next = pieces.get(at + 1);
            let pair = next.and_then(|next| self.pairs.get(&(piece.clone(), next.clone())));
            if let Some((text, next)) = pair.zip(next) {
                let word = Word { text: text.clone(), plural: false, known: true };
                list.push((format!("{piece} {next}"), vec![word]));
                at += 2;
                continue;
            }
            let mut words = Vec::new();
            if piece == "no" && next.is_some_and(|next| denied(next)) {
                words.push(Word { text: "no".to_owned(), plural: false, known: true });
            } else {
                self.push(piece, &mut words);
            }
            list.push((piece.clone(), words));
            at += 1;
        }
        list
    }

    fn push(&self, piece: &str, words: &mut Vec<Word>) {
        if let Some(word) = self.lookup(piece) {
            words.push(word);
            return;
        }
        if is_joiner(piece) {
            return;
        }
        if self.is_plain(piece) {
            words.push(Word { text: piece.to_owned(), plural: false, known: true });
            return;
        }
        if let Some(solved) = self.solved.read().ok().and_then(|seen| seen.get(piece).cloned()) {
            words.extend(solved);
            return;
        }
        let solved = self.solve(piece);
        if let Ok(mut seen) = self.solved.write() {
            seen.insert(piece.to_owned(), solved.clone());
        }
        words.extend(solved);
    }

    fn solve(&self, piece: &str) -> Vec<Word> {
        if let Some(parts) = self.split(piece) {
            return parts.iter().filter_map(|part| self.lookup(part)).collect();
        }
        let corrected = self.correct(piece);
        let known = corrected.is_some();
        vec![Word { text: corrected.unwrap_or_else(|| piece.to_owned()), plural: false, known }]
    }

    fn is_plain(&self, piece: &str) -> bool {
        self.plain.contains(piece) || singulars(piece).iter().any(|one| self.plain.contains(one))
    }

    fn lookup(&self, piece: &str) -> Option<Word> {
        let word = |text: &str, plural| Word { text: text.to_owned(), plural, known: true };
        if let Some(text) = self.variants.get(piece) {
            return Some(word(text, piece.ends_with('s') && !text.ends_with('s')));
        }
        if self.known.contains(piece) {
            return Some(word(piece, false));
        }
        let find = |form: &String| self.variants.get(form).or_else(|| self.known.get(form));
        let singles = singulars(piece);
        if let Some(text) = singles.iter().find_map(find) {
            return Some(word(text, true));
        }
        let other = other_gender(piece).and_then(|form| find(&form).cloned());
        if let Some(text) = other {
            return Some(word(&text, false));
        }
        let other = singles
            .iter()
            .filter_map(|one| other_gender(one))
            .find_map(|form| find(&form).cloned());
        other.map(|text| word(&text, true))
    }

    /// `nombremunicipioatencion` is three words written together.
    fn split(&self, piece: &str) -> Option<Vec<String>> {
        if piece.len() < 7 || !piece.is_ascii() {
            return None;
        }
        let mut best: Vec<Option<Vec<String>>> = vec![None; piece.len() + 1];
        best[0] = Some(Vec::new());
        for start in 0..piece.len() {
            let Some(so_far) = best[start].clone() else { continue };
            for end in (start + 2)..=piece.len() {
                let part = &piece[start..end];
                let joins = matches!(part, "de" | "del" | "la" | "el" | "en" | "por");
                let glued = PREFIXES.contains(&part) && end < piece.len() || SHORT.contains(&part);
                let long =
                    part.len() >= 4 && self.lookup(part).is_some_and(|word| whole(part, &word));
                if !(long || glued || joins && start > 0) {
                    continue;
                }
                if best[end].as_ref().is_none_or(|other| other.len() > so_far.len() + 1) {
                    let mut parts = so_far.clone();
                    parts.push(part.to_owned());
                    best[end] = Some(parts);
                }
            }
        }
        let shorts = |parts: &Vec<String>| parts.iter().all(|part| part.len() < 4);
        best.pop().flatten().filter(|parts| parts.len() > 1 && !shorts(parts))
    }

    /// A cut word (`departamen`) or one with a single slip (`cateforia`).
    fn correct(&self, piece: &str) -> Option<String> {
        if piece.len() < 5 || piece.bytes().any(|b| b.is_ascii_digit()) {
            return None;
        }
        let same_letter = self.by_letter.get(&piece.chars().next()?)?;
        let mut longer = same_letter.iter().filter(|word| word.starts_with(piece));
        if let (Some(word), None) = (longer.next(), longer.next()) {
            return Some(word.clone());
        }
        if piece.len() < 7 {
            return None;
        }
        same_letter.iter().find(|word| word.len() >= 7 && one_slip(piece, word)).cloned()
    }
}

/// Whether the piece is a full word and not the beginning of one.
fn whole(piece: &str, word: &Word) -> bool {
    word.text.starts_with(piece)
        || singulars(piece).contains(&word.text)
        || word.text.len() == piece.len()
}

fn denied(next: &str) -> bool {
    let single = next.strip_suffix('s').unwrap_or(next);
    matches!(
        single,
        "aplica" | "cumple" | "sabe" | "tiene" | "corriente" | "pos" | "conforme" | "informa"
    ) || single.len() > 4
        && DENIED.iter().any(|end| single.ends_with(end))
        && !NUMBERED.contains(&single)
}

/// `privada` for `privado`. Only for adjectives, because `carga` is not a `cargo`.
fn other_gender(word: &str) -> Option<String> {
    const ENDINGS: &[&str] = &[
        "ad", "id", "iv", "ic", "ari", "ori", "os", "an", "in", "ern", "ut", "plet", "ect", "duct",
    ];
    let (stem, other) = match (word.strip_suffix('a'), word.strip_suffix('o')) {
        (Some(stem), _) => (stem, 'o'),
        (_, Some(stem)) => (stem, 'a'),
        _ => return None,
    };
    (word.len() > 5 && ENDINGS.iter().any(|end| stem.ends_with(end)))
        .then(|| format!("{stem}{other}"))
}

pub fn is_joiner(word: &str) -> bool {
    JOINERS.contains(&word)
}

/// `CAR_T1743_DIAS_MORA`: the superintendence of public services writes the number of its form
/// before the name of the column.
pub fn without_form(name: &str) -> &str {
    let mark = name.as_bytes().windows(5).position(|five| five.eq_ignore_ascii_case(b"car_t"));
    let own = mark.and_then(|at| {
        let form = &name[at + 5..];
        let own = form.trim_start_matches(|c: char| c.is_ascii_digit());
        own.strip_prefix('_').filter(|_| own.len() < form.len())
    });
    own.unwrap_or(name)
}

/// Cuts a name into lower-case pieces without accents.
fn pieces(name: &str) -> Vec<String> {
    let name = mend(without_form(name));
    let glued = !name.trim().contains(' ');
    let mut spaced = String::with_capacity(name.len() + 8);
    let mut low = 0;
    for letter in name.chars() {
        // `NombreMunicipio` is two words; `CoDIGO` is one badly written.
        if glued && letter.is_uppercase() && low >= 2 {
            spaced.push(' ');
        }
        spaced.push(letter);
        low = if letter.is_lowercase() { low + 1 } else { 0 };
    }
    let folded = numbered(&fold(&spaced));
    let mut list = Vec::new();
    let keep = |c: char| c.is_alphanumeric() || matches!(c, '%' | '#' | '°' | '/' | '$');
    for chunk in folded.split(|c: char| !keep(c)).filter(|chunk| !chunk.is_empty()) {
        if WHOLE.contains(&chunk) {
            list.push(chunk.to_owned());
            continue;
        }
        for part in chunk.split('/').filter(|part| !part.is_empty()) {
            if WHOLE.contains(&part) {
                list.push(part.to_owned());
            } else {
                digits_apart(part, &mut list);
            }
        }
    }
    drop_format(&mut list);
    let list = drop_letter(&name, list);
    drop_numbering(&name, list)
}

/// `D_GENERO`, `P_EDAD`: the letter names the form, not the column.
fn drop_letter(name: &str, mut list: Vec<String>) -> Vec<String> {
    let mut letters = name.trim_start().chars();
    let marked =
        letters.next().is_some_and(|c| c.is_ascii_alphabetic()) && letters.next() == Some('_');
    if marked && list.len() > 1 && list[0].len() == 1 && list[1].len() > 2 {
        list.remove(0);
    }
    list
}

/// `(dd/mm/aaaa)` and `(hh:mm)` say how to write the value, not what it is.
fn drop_format(list: &mut Vec<String>) {
    let mark = |word: &str| {
        matches!(word, "dd" | "aaaa" | "yyyy" | "aa" | "hh" | "ddmmaaaa" | "aaaammdd" | "ddmmyyyy")
    };
    if list.iter().any(|word| mark(word)) {
        list.retain(|word| !mark(word) && word != "mm" && word != "ss");
    }
}

/// "No." and "N°" count things, whatever comes next.
fn numbered(name: &str) -> String {
    let mut out = String::with_capacity(name.len());
    let mut rest = name;
    while let Some(at) = ["no.", "n°"].iter().filter_map(|mark| rest.find(mark)).min() {
        let starts = rest[..at].chars().next_back().is_none_or(|c| !c.is_alphanumeric());
        let size = if rest[at..].starts_with("no.") { 3 } else { "n°".len() };
        out.push_str(&rest[..at]);
        out.push_str(if starts { "numero " } else { &rest[at..at + size] });
        rest = &rest[at + size..];
    }
    out.push_str(rest);
    out
}

fn digits_apart(part: &str, list: &mut Vec<String>) {
    let mut current = String::new();
    for letter in part.chars() {
        let digit = letter.is_ascii_digit();
        let symbol = matches!(letter, '%' | '#' | '°' | '$');
        if let Some(last) = current.chars().last()
            && (symbol || last.is_ascii_digit() != digit || matches!(last, '%' | '#' | '$'))
        {
            list.push(std::mem::take(&mut current));
        }
        current.push(letter);
    }
    if !current.is_empty() {
        list.push(current);
    }
}

/// `B. IDIOMA`, `3) Municipio`: the mark only counts the columns.
fn drop_numbering(name: &str, mut list: Vec<String>) -> Vec<String> {
    let name = name.trim_start().trim_start_matches(['(', '[']);
    let marked = name.char_indices().take_while(|(_, c)| c.is_alphanumeric()).count();
    let after = name.chars().nth(marked);
    let is_no = list.first().is_some_and(|first| first == "numero" || first == "no");
    if list.len() > 1 && marked <= 2 && !is_no && matches!(after, Some('.' | ')' | '-' | ':')) {
        list.remove(0);
    }
    list
}

/// Repairs text that was decoded twice.
fn mend(name: &str) -> String {
    let name = &name.replace(['´', '`', '¨', '\u{2ca}', '\u{2019}', '\''], "");
    if !name.contains(['Ã', 'Â', '\u{fffd}']) {
        return name.clone();
    }
    let bytes: Option<Vec<u8>> = name.chars().map(|c| u8::try_from(u32::from(c)).ok()).collect();
    bytes
        .and_then(|bytes| String::from_utf8(bytes).ok())
        .unwrap_or_else(|| name.replace('\u{fffd}', ""))
}

fn singulars(word: &str) -> Vec<String> {
    let mut list = Vec::new();
    if word.len() > 4
        && let Some(stem) = word.strip_suffix("ces")
    {
        list.push(format!("{stem}z"));
    }
    if word.len() > 4
        && let Some(stem) = word.strip_suffix("es")
    {
        list.push(stem.to_owned());
    }
    if word.len() > 3
        && let Some(stem) = word.strip_suffix('s')
    {
        list.push(stem.to_owned());
    }
    list
}

/// Whether two words differ in one letter: changed, missing, extra or swapped with the next.
pub fn one_slip(a: &str, b: &str) -> bool {
    let (a, b): (Vec<char>, Vec<char>) = (a.chars().collect(), b.chars().collect());
    let same = a.iter().zip(&b).take_while(|(x, y)| x == y).count();
    let (rest_a, rest_b) = (&a[same..], &b[same..]);
    match rest_a.len().cmp(&rest_b.len()) {
        std::cmp::Ordering::Equal => {
            rest_a.len() <= 1
                || rest_a[1..] == rest_b[1..]
                || rest_a[0] == rest_b[1] && rest_a[1] == rest_b[0] && rest_a[2..] == rest_b[2..]
        }
        std::cmp::Ordering::Greater => rest_a[1..] == *rest_b,
        std::cmp::Ordering::Less => *rest_a == rest_b[1..],
    }
}
