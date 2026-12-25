//! A public body in the middle of a sentence: `la Alcaldía de Ejemplo`, `el Hospital San Rafael`.
//! SECOP II writes most of their names in capitals and without accents.

use traza_kit::{
    spelling::{accented, bare},
    text::{capital, fold},
};

/// First words of the names that go with «la».
const FEMININE: &str = "administracion administradora aeronautica agencia alcaldia armada asamblea \
    asociacion auditoria autoridad biblioteca brigada caja camara clinica comisaria comision \
    compania contaduria contraloria cooperativa corporacion defensoria direccion empresa entidad \
    escuela ese federacion fiscalia fuerza fundacion gobernacion imprenta industria institucion \
    jefatura junta loteria oficina personeria policia presidencia procuraduria promotora rama red \
    registraduria secretaria sociedad subred superintendencia tesoreria unidad universidad \
    veeduria vicepresidencia \
    adres anh ani anla anm ant car cas crc cvc cvs dian esap unp upra uspec";

/// The same with «el».
const MASCULINE: &str = "aeropuerto archivo area banco batallon canal centro club colegio comando \
    comite concejo conservatorio consejo consorcio cuerpo departamento distrito ejercito \
    establecimiento fondo grupo hospital instituto jardin laboratorio liceo metro ministerio \
    municipio museo observatorio organismo parque patrimonio politecnico programa sanatorio \
    sector senado servicio sistema teatro tecnologico tribunal \
    dane dapre dnp dps fna ica icbf icetex icfes ideam idipron idrd idu igac ihss inci inm inpec \
    ins insor invias invima sena";

/// Initials that a name in capitals does not turn into a word.
const INITIALS: &str = "adres anh ani anla anm ant bic cas crc cvc cvs dane dapre dian dnp dps epm \
    eps esap ese esp fna ica icbf icetex icfes idea ideam idipron idrd idu igac ii iii inci inm \
    inpec ins insor invias invima ips iv sa sas sena sgc uae unp upra uspec vi vii viii ix";

/// Words that link others and stay small, unless a name begins with one.
const LINKS: &str = "a al con de del e el en la las los para por y";

fn has(list: &str, word: &str) -> bool {
    list.split_whitespace().any(|known| known == word)
}

/// The name as a person writes it. The ones that already mix capitals stay as they are.
pub fn written(name: &str) -> String {
    if name.chars().any(char::is_lowercase) {
        return name.split_whitespace().collect::<Vec<_>>().join(" ");
    }
    name.split_whitespace().enumerate().map(word).collect::<Vec<_>>().join(" ")
}

fn word((index, word): (usize, &str)) -> String {
    let (before, middle, after) = bare(word);
    let plain = fold(middle).replace('.', "");
    let consonants = plain.len() > 1 && !plain.contains(['a', 'e', 'i', 'o', 'u', 'y']);
    if middle.contains('.') || consonants || has(INITIALS, &plain) {
        return word.to_owned();
    }
    if index > 0 && has(LINKS, &plain) {
        return word.to_lowercase();
    }
    format!("{before}{}{after}", capital(&accented(middle)))
}

/// The name with its article, to follow a verb: `¿Cuánto tarda en pagar la Alcaldía de Ejemplo?`
pub fn called(name: &str) -> String {
    let name = written(name);
    let first = name.split_whitespace().next().unwrap_or_default();
    let first = fold(first).replace('.', "");
    match (has(FEMININE, &first), has(MASCULINE, &first)) {
        (true, _) => format!("la {name}"),
        (_, true) => format!("el {name}"),
        _ => name,
    }
}
