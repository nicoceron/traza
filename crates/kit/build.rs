//! Joins the message files of every slice into one sorted table.

use std::{collections::BTreeMap, env, fmt::Write as _, fs, path::Path};

fn main() {
    let root = Path::new(&env::var("CARGO_MANIFEST_DIR").unwrap()).join("messages");
    println!("cargo:rerun-if-changed={}", root.display());
    let mut table = BTreeMap::new();
    for file in fs::read_dir(&root).unwrap() {
        let path = file.unwrap().path();
        println!("cargo:rerun-if-changed={}", path.display());
        let text = fs::read_to_string(&path).unwrap();
        for line in text.lines().filter(|line| !line.trim().is_empty()) {
            let (code, message) = line
                .split_once('\t')
                .unwrap_or_else(|| panic!("{}: `{line}` needs a tab", path.display()));
            if let Some(old) = table.insert(code.to_owned(), message.trim().to_owned()) {
                assert!(old == message.trim(), "{code} has two messages");
            }
        }
    }
    let mut out = String::from("static MESSAGES: &[(&str, &str)] = &[\n");
    for (code, message) in table {
        writeln!(out, "    ({code:?}, {message:?}),").unwrap();
    }
    out.push_str("];\n");
    fs::write(Path::new(&env::var("OUT_DIR").unwrap()).join("messages.rs"), out).unwrap();
}
