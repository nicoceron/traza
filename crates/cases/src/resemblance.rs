//! What speaks for and against two directory records being the same company.
//!
//! It helps a person to look at them. No combination of signs decides anything.

use traza_kit::{
    choice, nit,
    text::{fold, words},
};

use crate::{directory, work::Evidence};

choice! {
    pub enum Weight {
        For = "for" => "A favor",
        Against = "against" => "En contra",
        Open = "open" => "No alcanza para saber",
    }
}

pub struct Sign {
    pub weight: Weight,
    pub text: String,
}

fn sign(weight: Weight, text: impl Into<String>) -> Sign {
    Sign { weight, text: text.into() }
}

pub fn compare(one: &Evidence, other: &Evidence) -> Vec<Sign> {
    let mut signs = vec![numbers(one, other), names(&one.title(), &other.title())];
    signs.extend(shared(one, other, "city", "Los dos están en", "Están en ciudades distintas,"));
    signs.extend(shared(
        one,
        other,
        "activity",
        "Los dos declaran la actividad",
        "Declaran actividades distintas,",
    ));
    let numbers = [one, other].map(renamed);
    let twice = numbers[0] == numbers[1];
    for number in numbers.into_iter().skip(usize::from(twice)).flatten() {
        let text = format!("El directorio tiene el NIT {number} con más de un nombre");
        signs.push(sign(Weight::Open, text));
    }
    signs
}

/// The NIT of a record that the directory lists under several names.
fn renamed(item: &Evidence) -> Option<String> {
    let several = item.payload.get("literal_name_conflict").is_some_and(|value| *value == true);
    let ending = || directory::ending(item).map(|ending| format!("terminado en {ending}"));
    let number = directory::tax_id(item).map(|id| nit::display(&id)).or_else(ending);
    number.filter(|_| several)
}

fn numbers(one: &Evidence, other: &Evidence) -> Sign {
    if let (Some(a), Some(b)) = (directory::tax_id(one), directory::tax_id(other)) {
        return if a == b {
            sign(Weight::For, format!("Los dos tienen el NIT {}", nit::display(&a)))
        } else {
            let (a, b) = (nit::display(&a), nit::display(&b));
            sign(Weight::Against, format!("Los NIT son distintos, {a} y {b}"))
        };
    }
    match (directory::ending(one), directory::ending(other)) {
        (Some(a), Some(b)) if a == b => sign(
            Weight::Open,
            format!("Los dos NIT terminan en {a}, pero la fuente oculta el resto de alguno"),
        ),
        (Some(a), Some(b)) => {
            sign(Weight::Against, format!("Los NIT terminan distinto, en {a} y en {b}"))
        }
        _ => sign(Weight::Open, "Falta el NIT de al menos uno de los registros"),
    }
}

fn names(one: &str, other: &str) -> Sign {
    let (a, b) = (core(one), core(other));
    if fold(one) == fold(other) {
        sign(Weight::For, "Los dos tienen el mismo nombre")
    } else if a == b {
        sign(Weight::For, "Los nombres son iguales sin contar el tipo de sociedad")
    } else if likeness(&a, &b) >= ALIKE {
        sign(
            Weight::Open,
            "Los nombres se parecen, y un nombre parecido no prueba que sean la misma empresa",
        )
    } else {
        sign(Weight::Against, "Los nombres no se parecen")
    }
}

/// A plain value both records bring. Nothing to say when one of them lacks it.
fn shared(one: &Evidence, other: &Evidence, field: &str, same: &str, not: &str) -> Option<Sign> {
    let (a, b) = (one.text(field)?, other.text(field)?);
    Some(if fold(a) == fold(b) {
        sign(Weight::For, format!("{same} {a}"))
    } else {
        sign(Weight::Against, format!("{not} {a} y {b}"))
    })
}

/// Share of letter pairs from which two names start to look alike to a person.
pub const ALIKE: f64 = 0.6;

const LEGAL_FORMS: [&str; 14] = [
    "sas", "sa", "ltda", "limitada", "esp", "ese", "eu", "cia", "compania", "scs", "sca", "bic",
    "sociedad", "anonima",
];

/// The words that distinguish a company, without its legal form or loose letters.
pub fn core(name: &str) -> String {
    let kept: Vec<String> = words(name)
        .into_iter()
        .filter(|word| word.len() > 1 && !LEGAL_FORMS.contains(&word.as_str()))
        .collect();
    kept.join(" ")
}

/// Share of letter pairs that two texts have in common, from 0 to 1.
pub fn likeness(one: &str, other: &str) -> f64 {
    let pairs =
        |text: &str| -> Vec<(char, char)> { text.chars().zip(text.chars().skip(1)).collect() };
    let (a, mut b) = (pairs(one), pairs(other));
    let total = a.len() + b.len();
    let mut common = 0;
    for pair in a {
        if let Some(at) = b.iter().position(|other| *other == pair) {
            b.swap_remove(at);
            common += 2;
        }
    }
    if total == 0 { 0.0 } else { f64::from(common) / total as f64 }
}
