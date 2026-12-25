//! From published figures to tables: which ones share a table, and what its rows and columns are.

use traza_kit::{
    digest,
    text::{fold, small},
};

use super::{
    Line, Question, Split, Table,
    names::{Read, TOTAL, negative, note, positive},
};
use crate::{brief::care::Annex, estimates::Estimate};

/// Puts figures together by question, in the order they come.
pub fn group<'a>(rows: impl IntoIterator<Item = &'a Estimate<'a>>) -> Vec<Question<'a>> {
    let mut groups: Vec<((&str, String), Vec<Read>)> = Vec::new();
    for row in rows {
        let read = Read::new(row);
        let id = (&*row.family, fold(&read.question));
        // Figures of one question come together, so the last groups are the likely ones.
        match groups.iter_mut().rev().find(|(known, _)| *known == id) {
            Some((_, reads)) => reads.push(read),
            None => groups.push((id, vec![read])),
        }
    }
    let question = |((family, folded), reads): ((&'a str, String), Vec<Read<'a>>)| {
        let key = digest(&[family, &folded])[..12].to_owned();
        Question::new(key, family, reads[0].question.clone(), tables(&reads))
    };
    groups.into_iter().map(question).collect()
}

/// Separates populations, annexes, units and periods, the largest population first.
fn tables<'a>(reads: &[Read<'a>]) -> Vec<Table<'a>> {
    let id = |read: &Read<'a>| {
        let row = read.row;
        (read.population.clone(), row.geographic_scope.as_deref(), &*row.unit, &*row.period)
    };
    let mut groups: Vec<(_, Vec<&Read<'a>>)> = Vec::new();
    for read in reads {
        let id = id(read);
        match groups.iter_mut().find(|(known, _)| *known == id) {
            Some((_, group)) => group.push(read),
            None => groups.push((id, vec![read])),
        }
    }
    let people = |population: &str| {
        let of = reads.iter().filter(|read| read.population == population);
        let sizes = of.filter_map(|read| read.row.denominator.as_ref()?.published_value);
        sizes.fold(0.0, f64::max)
    };
    groups.sort_by(|a, b| people(&b.0.0).total_cmp(&people(&a.0.0)));
    groups.iter().flat_map(|(_, reads)| split(reads)).collect()
}

/// One population seen by sex, by place and by age, as far as each was published.
fn split<'a>(reads: &[&Read<'a>]) -> Vec<Table<'a>> {
    let names = Names::new(reads);
    let kept: Vec<&Read> = reads.iter().copied().filter(|read| !names.opposite(read)).collect();
    let halved = kept.len() < reads.len();
    let mut answers: Vec<String> = Vec::new();
    for read in &kept {
        push(&mut answers, names.of(read));
    }
    let single = answers.len() == 1;
    let everyone = |read: &Read| read.age.is_none() && read.whole;
    // Whether ages or places were also published for men and for women.
    let crossed = kept.iter().any(|read| read.sex != TOTAL && !everyone(read));
    let by_sex = |read: &Read| read.sex.to_owned();
    let of = |split: Split| -> Vec<&Read<'a>> {
        let picked = kept.iter().filter(|read| {
            let general = read.sex == TOTAL || crossed;
            match split {
                Split::Age => read.whole && (read.age.is_some() || general),
                Split::Place => read.age.is_none() && (!read.whole || general),
                Split::Nothing | Split::Sex => everyone(read),
            }
        });
        picked.copied().collect()
    };
    let make = |split: Split, rows: &dyn Fn(&Read) -> String, columns: &dyn Fn(&Read) -> String| {
        let (columns, rows) = pivot(&of(split), rows, columns);
        let first = kept[0];
        Table {
            population: first.population.clone(),
            note: note(&first.row.population),
            annex: first.row.geographic_scope.as_deref().and_then(Annex::parse),
            unit: &first.row.unit,
            period: &first.row.period,
            split,
            head: "Respuesta",
            answer: None,
            columns,
            rows,
            halved,
        }
    };
    let aged = kept.iter().any(|read| read.age.is_some());
    let placed = kept.iter().any(|read| !read.whole);
    let sexes = kept.iter().any(|read| read.sex != TOTAL);
    let answer = Some(answers[0].clone()).filter(|answer| *answer != TOTAL);
    let mut tables = Vec::new();
    let alone = !aged && !placed;
    if kept.iter().any(|read| everyone(read)) && (alone || sexes && !crossed) {
        let split = if sexes { Split::Sex } else { Split::Nothing };
        tables.push(make(split, &|read| names.of(read), &by_sex));
    }
    let all_ages = if single { "Todas las edades" } else { TOTAL };
    let age = |read: &Read| read.age.clone().unwrap_or_else(|| all_ages.into());
    let place = |read: &Read| read.place.clone();
    for (split, published, head, group) in [
        (Split::Place, placed, "Lugar", &place as &dyn Fn(&Read) -> String),
        (Split::Age, aged, "Edad", &age as &dyn Fn(&Read) -> String),
    ] {
        if published && single {
            tables.push(Table { answer: answer.clone(), head, ..make(split, group, &by_sex) });
        } else if published {
            tables.push(make(split, &|read| names.of(read), group));
        }
    }
    tables
}

/// Places each figure by its row and column. Annexes repeat the total of a population in every
/// table, always with the same value, so the first one stands for all.
fn pivot<'a>(
    reads: &[&Read<'a>],
    row: &dyn Fn(&Read) -> String,
    column: &dyn Fn(&Read) -> String,
) -> (Vec<String>, Vec<Line<'a>>) {
    let mut columns = Vec::new();
    for read in reads {
        push(&mut columns, column(read));
    }
    // Sexes follow the order Total, Hombres, Mujeres, and any total goes first.
    columns.sort_by_key(|name| {
        ["Total", "Hombres", "Mujeres"].iter().position(|n| n == name).unwrap_or(1)
    });
    let mut lines: Vec<Line> = Vec::new();
    for read in reads {
        let name = row(read);
        let line = lines.iter().position(|line| line.name == name).unwrap_or_else(|| {
            lines.push(Line { name, cells: vec![None; columns.len()] });
            lines.len() - 1
        });
        let at = columns.iter().position(|known| *known == column(read)).unwrap_or_default();
        lines[line].cells[at].get_or_insert(read.row);
    }
    (columns, lines)
}

fn push(list: &mut Vec<String>, name: String) {
    if !list.contains(&name) {
        list.push(name);
    }
}

/// How the rows of a population are called. `Libros — Sí` is just `Libros`, with or without
/// `Libros — No` beside it, because one figure is what the other leaves.
struct Names {
    /// Things answered only with yes or no.
    asked: Vec<Option<String>>,
}

impl Names {
    fn new(reads: &[&Read]) -> Self {
        let mut items: Vec<Option<String>> = Vec::new();
        for read in reads {
            if !items.contains(&read.item) {
                items.push(read.item.clone());
            }
        }
        items.retain(|item| {
            let mut answers = Vec::new();
            for read in reads.iter().filter(|read| read.item == *item) {
                push(&mut answers, read.answer.clone().unwrap_or_default());
            }
            let (yes, rest): (Vec<_>, Vec<_>) = answers.iter().partition(|answer| positive(answer));
            yes.len() == 1 && rest.len() < 2 && rest.iter().all(|answer| negative(answer))
        });
        Self { asked: items }
    }

    fn opposite(&self, read: &Read) -> bool {
        self.asked.contains(&read.item) && read.answer.as_deref().is_some_and(negative)
    }

    fn of(&self, read: &Read) -> String {
        match (&read.item, &read.answer) {
            (Some(item), _) if self.asked.contains(&read.item) => item.clone(),
            // `Personas que leyeron revistas` already say what they do every day.
            (Some(item), Some(answer)) if !fold(&read.population).contains(&fold(item)) => {
                format!("{item}, {}", small(answer))
            }
            (_, Some(answer)) => answer.clone(),
            (item, None) => item.clone().unwrap_or_else(|| TOTAL.into()),
        }
    }
}
