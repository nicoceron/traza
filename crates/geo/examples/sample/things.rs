//! Buildings, road crashes and facilities of the invented neighbourhood.

use std::ops::Range;

use chrono::NaiveDate;
use serde_json::{Map, Value, json};

use crate::{
    random::Random,
    town::{Block, Spot, Town},
};

type Row = (Map<String, Value>, Value);

fn row(values: Value, geometry: Value) -> Row {
    let Value::Object(values) = values else { unreachable!("a row is an object") };
    (values, geometry)
}

/// How far from the centre the sample has buildings, in metres.
const BUILT_WITHIN: f64 = 330.0;

/// A piece of a building as the cadastre records it.
struct Piece {
    outline: Vec<Spot>,
    lot: i64,
    /// Floor where it starts.
    starts: i64,
    floors: i64,
    cantilever: bool,
}

pub fn buildings(town: &Town, random: &mut Random) -> Vec<Row> {
    let mut rows = Vec::new();
    for block in &town.blocks {
        let built = block.floors > 0.0 && block.middle[0].hypot(block.middle[1]) < BUILT_WITHIN;
        if !built {
            continue;
        }
        for (index, piece) in pieces(block, random).into_iter().enumerate() {
            let floors = match rows.len() % 101 {
                40 => Value::Null,
                // The cadastre writes zero when nobody counted.
                41 => 0.into(),
                _ => piece.floors.into(),
            };
            let deep = if piece.floors > 5 { random.whole(1, 2) } else { 0 };
            let lot = format!("00{:07}{:03}", block.id, piece.lot);
            rows.push(row(
                json!({
                    "CONCODIGO": format!("{lot}{index:03}"),
                    "LOTECODIGO": lot,
                    "CONNPISOS": floors,
                    "CONALTURA": piece.starts,
                    "CONNSOTANO": if piece.starts == 0 { deep } else { 0 },
                    "CONTSEMIS": i64::from(random.chance(0.04)),
                    "CONVOLADIZ": i64::from(piece.cantilever),
                    "CONMEJORA": i64::from(random.chance(0.02)),
                }),
                town.area(&[piece.outline]),
            ));
        }
    }
    rows
}

fn pieces(block: &Block, random: &mut Random) -> Vec<Piece> {
    if block.cut || block.floors > 8.0 {
        return towers(block, random);
    }
    let side = |axis: usize| {
        let line = block.outline.iter().map(|spot| spot[axis]);
        line.clone().fold(f64::MAX, f64::min)..line.fold(f64::MIN, f64::max)
    };
    let (wide, tall) = (side(0), side(1));
    let middle = f64::midpoint(tall.start, tall.end);
    let mut pieces = Vec::new();
    let mut lot = 1;
    for front in [tall.start, tall.end] {
        let deep = middle - front;
        let mut at = wide.start + 5.0;
        while at < wide.end - 13.0 {
            let until = (at + random.between(11.0, 24.0)).min(wide.end - 5.0);
            house(&mut pieces, at..until, front, deep, lot, block.floors, random);
            at = until + 0.2;
            lot += 1;
        }
    }
    pieces
}

/// One lot between two others, with its yard behind.
fn house(
    pieces: &mut Vec<Piece>,
    along: Range<f64>,
    front: f64,
    deep: f64,
    lot: i64,
    usual: f64,
    random: &mut Random,
) {
    let floors = (usual + random.between(-1.2, 1.4)).round().max(1.0) as i64;
    let back = front + deep * random.between(0.58, 0.9);
    let (left, right) = (along.start, along.end);
    let outline = if random.chance(0.3) {
        // The yard takes a corner of the building.
        let (inner, step) =
            (left + (right - left) * random.between(0.4, 0.65), front + deep * 0.45);
        vec![
            [left, front],
            [right, front],
            [right, step],
            [inner, step],
            [inner, back],
            [left, back],
        ]
    } else {
        vec![[left, front], [right, front], [right, back], [left, back]]
    };
    pieces.push(Piece { outline, lot, starts: 0, floors, cantilever: false });
    if floors > 1 && random.chance(0.14) {
        let out = front - deep.signum() * 0.9;
        let outline = vec![[left, out], [right, out], [right, front], [left, front]];
        pieces.push(Piece { outline, lot, starts: 1, floors: floors - 1, cantilever: true });
    }
}

/// A low building that fills the block, with a taller one over it.
fn towers(block: &Block, random: &mut Random) -> Vec<Piece> {
    let toward = |part: f64, shift: Spot| -> Vec<Spot> {
        let [x, y] = block.middle;
        let near = |spot: &Spot| {
            [x + (spot[0] - x) * part + shift[0], y + (spot[1] - y) * part + shift[1]]
        };
        block.outline.iter().map(near).collect()
    };
    let base = random.whole(1, 3);
    let whole =
        |outline, starts, floors| Piece { outline, lot: 1, starts, floors, cantilever: false };
    let mut pieces = vec![whole(toward(0.9, [0.0; 2]), 0, base)];
    if block.floors > 3.0 {
        let floors = (block.floors as i64 + random.whole(0, 4)).max(4);
        let shift = [random.between(-6.0, 6.0), random.between(-4.0, 4.0)];
        pieces.push(whole(toward(0.42, shift), base, floors));
    }
    pieces
}

/// Crashes at the corners of the plan, more of them on the avenues.
pub fn crashes(town: &Town, amount: usize, random: &mut Random) -> Vec<Row> {
    // Weight of each hour of the day.
    const HOURS: [f64; 24] = [
        2.0, 1.6, 1.3, 1.1, 1.4, 2.6, 4.8, 6.0, 5.2, 4.4, 4.2, 4.6, 5.0, 5.2, 5.4, 5.3, 5.4, 6.2,
        6.6, 5.6, 4.4, 3.6, 3.0, 2.5,
    ];
    let hours: Vec<(i64, f64)> = (0..24).zip(HOURS).collect();
    let corner = |random: &mut Random| {
        let column = random.whole(0, town.columns.len() as i64 - 2) as usize;
        let line = random.whole(0, town.rows.len() as i64 - 2) as usize;
        let (left, below) = (town.columns[column], town.rows[line]);
        let wide = usize::from(left.avenue) + usize::from(below.avenue);
        let at = [
            f64::midpoint(left.to, town.columns[column + 1].from),
            f64::midpoint(below.to, town.rows[line + 1].from),
        ];
        (at, wide)
    };
    (0..amount)
        .map(|index| {
            let (at, _) = (0..4).map(|_| corner(random)).max_by_key(|(_, wide)| *wide).unwrap_or_default();
            let at = if random.chance(0.35) { corner(random).0 } else { at };
            let spot = [at[0] + random.between(-7.0, 7.0), at[1] + random.between(-7.0, 7.0)];
            let year = 2015 + random.whole(0, 11) as i32;
            let last = if year == 2026 { 330 } else { 365 };
            let day = random.whole(1, last) as u32;
            let day = NaiveDate::from_yo_opt(year, day).unwrap_or_default();
            // Since 2023 hardly anyone reports a crash without injuries.
            let harmless = if year < 2023 { 49.0 } else { 7.0 };
            let severity = random.pick(&[
                ("CON HERIDOS", 48.0),
                ("CON MUERTOS", 2.4),
                ("SOLO DANOS", harmless),
            ]);
            let class = random.pick(&[
                ("CHOQUE", 75.0),
                ("ATROPELLO", 17.0),
                ("CAIDA DE OCUPANTE", 4.5),
                ("VOLCAMIENTO", 2.5),
                ("OTRO", 1.0),
            ]);
            let clock = format!("{:02}:{:02}:00", random.pick(&hours), random.whole(0, 59));
            row(
                json!({
                    "FORMULARIO": format!("MUESTRA{index:06}"),
                    "FECHA_OCURRENCIA_ACC": day.and_time(chrono::NaiveTime::MIN).and_utc().timestamp_millis(),
                    "ANO_OCURRENCIA_ACC": year,
                    "HORA_OCURRENCIA_ACC": if index % 211 == 60 { Value::Null } else { clock.into() },
                    "GRAVEDAD": severity,
                    "CLASE_ACC": class,
                    "LOCALIDAD": if spot[1] > 0.0 { "MUESTRA NORTE" } else { "MUESTRA SUR" },
                }),
                town.point(spot),
            )
        })
        .collect()
}

/// Group, subgroup, type and names. All of them are invented.
const FACILITIES: [(&str, &str, &str, &[&str]); 13] = [
    (
        "Educación",
        "Educación básica y media",
        "Colegio",
        &[
            "Colegio Sietecueros",
            "Colegio Ríofrío del Bosque",
            "Colegio Las Mirlas",
            "Colegio El Copetón",
        ],
    ),
    (
        "Educación",
        "Educación inicial",
        "Jardín infantil",
        &["Jardín infantil Pie de Luna", "Jardín infantil Semillero", "Jardín infantil Caracolí"],
    ),
    ("Educación", "Educación superior", "Universidad", &["Universidad del Molino"]),
    (
        "Parques y zonas verdes",
        "Parque",
        "Parque de barrio",
        &[
            "Parque de la Quebrada",
            "Parque Los Arrayanes",
            "Parque El Trompo",
            "Parque del Sauce",
            "Parque La Cometa",
            "Parque Alfareros",
            "Parque Dos Puentes",
            "Parque El Mirador",
        ],
    ),
    (
        "Financiero",
        "Servicios bancarios",
        "Oficina bancaria",
        &[
            "Oficina bancaria de la plaza",
            "Oficina bancaria del puente",
            "Oficina bancaria de la avenida",
        ],
    ),
    (
        "Culto religioso",
        "Lugar de culto",
        "Templo",
        &["Capilla del Alto", "Templo de la Quebrada", "Parroquia del Molino"],
    ),
    (
        "Salud",
        "Atención en salud",
        "Centro de salud",
        &["Centro de salud La Mirla", "Consultorios del Sauce", "Clínica del Molino"],
    ),
    (
        "Bienestar social",
        "Atención social",
        "Centro comunitario",
        &["Casa comunitaria El Fogón", "Comedor comunitario La Olla"],
    ),
    ("Seguridad ciudadana", "Policía", "Puesto de atención", &["Puesto de atención de la plaza"]),
    (
        "Transporte",
        "Transporte público",
        "Paradero",
        &["Paradero de la avenida norte", "Paradero de la avenida sur", "Paradero del puente"],
    ),
    (
        "Administración pública",
        "Atención a la ciudadanía",
        "Punto de atención",
        &["Punto de atención del Molino"],
    ),
    (
        "Cultura",
        "Biblioteca y museo",
        "Biblioteca",
        &["Biblioteca Arrayanes", "Casa de la cultura del Molino"],
    ),
    (
        "Abastecimiento de alimentos",
        "Plaza de mercado",
        "Plaza de mercado",
        &["Plaza de mercado El Fogón"],
    ),
];

pub fn facilities(town: &Town, random: &mut Random) -> Vec<Row> {
    let mut rows = Vec::new();
    for (group, subgroup, item, names) in FACILITIES {
        for name in names {
            let block = &town.blocks[random.whole(0, town.blocks.len() as i64 - 1) as usize];
            let [x, y] = block.middle;
            let spot = [x + random.between(-14.0, 14.0), y + random.between(-9.0, 9.0)];
            let values =
                json!({"utop_texto": name, "ngrup": group, "nsubgrup": subgroup, "nitem": item});
            rows.push(row(values, town.point(spot)));
        }
    }
    // One that the source placed in another department. The builder leaves it out and says so.
    rows.push(row(
        json!({"utop_texto": "Paradero lejano", "ngrup": "Transporte",
            "nsubgrup": "Transporte público", "nitem": "Paradero"}),
        json!({"type": "Point", "coordinates": [-70.2, 5.1]}),
    ));
    rows
}
