//! Embeds the static assets and names each one after its content, so browsers can keep them
//! forever.

use std::{collections::BTreeMap, env, fmt::Write as _, fs, path::Path};

use sha2::{Digest, Sha256};

fn main() {
    let root = Path::new(&env::var("CARGO_MANIFEST_DIR").unwrap()).join("assets");
    println!("cargo:rerun-if-changed={}", root.display());
    let mut files = BTreeMap::new();
    collect(&root, &root, &mut files);

    let target = env::var("OUT_DIR").unwrap();
    let hash = |bytes: &[u8]| -> String {
        Sha256::digest(bytes).iter().take(6).map(|byte| format!("{byte:02x}")).collect()
    };
    // Stylesheets point at other assets by their final address.
    let fixed: Vec<(String, String)> = files
        .iter()
        .filter(|(name, _)| !name.ends_with(".css"))
        .map(|(name, path)| (name.clone(), format!("/a/{}/{name}", hash(&fs::read(path).unwrap()))))
        .collect();
    let mut out = String::from("pub static ASSETS: &[Asset] = &[\n");
    for (name, path) in &mut files {
        println!("cargo:rerun-if-changed={path}");
        if name.ends_with(".css") {
            let mut text = fs::read_to_string(&*path).unwrap();
            for (asset, address) in &fixed {
                text = text.replace(&format!("url(\"{asset}\")"), &format!("url(\"{address}\")"));
            }
            *path = format!("{target}/{}", name.replace('/', "-"));
            fs::write(&*path, text).unwrap();
        }
        let hash = hash(&fs::read(&*path).unwrap());
        writeln!(
            out,
            "    Asset {{ name: {name:?}, hash: {hash:?}, bytes: include_bytes!({path:?}) }},"
        )
        .unwrap();
    }
    out.push_str("];\n");
    fs::write(Path::new(&target).join("assets.rs"), out).unwrap();
}

fn collect(root: &Path, dir: &Path, files: &mut BTreeMap<String, String>) {
    for entry in fs::read_dir(dir).unwrap() {
        let path = entry.unwrap().path();
        if path.is_dir() {
            collect(root, &path, files);
        } else if !path.file_name().unwrap().to_string_lossy().starts_with('.') {
            let name = path.strip_prefix(root).unwrap().to_string_lossy().replace('\\', "/");
            files.insert(name, path.display().to_string());
        }
    }
}
