fn main() {
    let atlas = traza_atlas::atlas::atlas().unwrap();
    for id in std::env::args().skip(1) {
        let Some((table, _, plan)) = atlas.table(&id) else {
            println!("{id} no");
            continue;
        };
        let out: Vec<&str> = (0..table.cols.len())
            .filter(|at| !plan.columns.contains(at))
            .map(|at| table.cols[at].field.as_str())
            .collect();
        println!(
            "\n{id} {} rows {:?} bring {:?}\n  out: {}",
            table.name,
            table.rows,
            plan.bring,
            out.join(" ")
        );
        println!(
            "  in: {}",
            plan.columns
                .iter()
                .map(|at| table.cols[*at].field.as_str())
                .collect::<Vec<_>>()
                .join(" ")
        );
    }
}
