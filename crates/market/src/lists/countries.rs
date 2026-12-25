//! Names of the countries that international lists write in English.

const NAMES: [(&str, &str); 62] = [
    ("afghanistan", "Afganistán"),
    ("algeria", "Argelia"),
    ("argentina", "Argentina"),
    ("belarus", "Bielorrusia"),
    ("belgium", "Bélgica"),
    ("belize", "Belice"),
    ("bolivia", "Bolivia"),
    ("brazil", "Brasil"),
    ("burma", "Birmania"),
    ("canada", "Canadá"),
    ("chile", "Chile"),
    ("china", "China"),
    ("costa rica", "Costa Rica"),
    ("cuba", "Cuba"),
    ("cyprus", "Chipre"),
    ("dominican republic", "República Dominicana"),
    ("ecuador", "Ecuador"),
    ("egypt", "Egipto"),
    ("el salvador", "El Salvador"),
    ("france", "Francia"),
    ("germany", "Alemania"),
    ("greece", "Grecia"),
    ("guatemala", "Guatemala"),
    ("haiti", "Haití"),
    ("honduras", "Honduras"),
    ("india", "India"),
    ("indonesia", "Indonesia"),
    ("iran", "Irán"),
    ("iran, islamic republic of", "Irán"),
    ("iraq", "Irak"),
    ("israel", "Israel"),
    ("italy", "Italia"),
    ("japan", "Japón"),
    ("korea, north", "Corea del Norte"),
    ("korea, south", "Corea del Sur"),
    ("lebanon", "Líbano"),
    ("libya", "Libia"),
    ("malaysia", "Malasia"),
    ("mexico", "México"),
    ("netherlands", "Países Bajos"),
    ("nicaragua", "Nicaragua"),
    ("pakistan", "Pakistán"),
    ("panama", "Panamá"),
    ("paraguay", "Paraguay"),
    ("peru", "Perú"),
    ("philippines", "Filipinas"),
    ("poland", "Polonia"),
    ("russia", "Rusia"),
    ("russian federation", "Rusia"),
    ("saudi arabia", "Arabia Saudita"),
    ("singapore", "Singapur"),
    ("south africa", "Sudáfrica"),
    ("spain", "España"),
    ("switzerland", "Suiza"),
    ("syria", "Siria"),
    ("syrian arab republic", "Siria"),
    ("turkey", "Turquía"),
    ("ukraine", "Ucrania"),
    ("united arab emirates", "Emiratos Árabes Unidos"),
    ("united kingdom", "Reino Unido"),
    ("united states", "Estados Unidos"),
    ("uruguay", "Uruguay"),
];

/// The usual name in Spanish, or the text as it came when it is not a common one.
pub fn spanish(country: &str) -> String {
    let one = |country: &str| {
        let plain = traza_kit::text::fold(country.trim());
        NAMES
            .iter()
            .find(|(english, _)| *english == plain)
            .map_or_else(|| country.trim().to_owned(), |(_, spanish)| (*spanish).to_owned())
    };
    let whole = one(country);
    if whole != country.trim() || !country.contains(',') {
        return whole;
    }
    country.split(',').map(one).collect::<Vec<_>>().join(", ")
}
