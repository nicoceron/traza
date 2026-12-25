//! What can be typed after `traza`.

use std::{net::IpAddr, path::PathBuf, process::exit};

use clap::{
    ArgAction, Args, Parser, Subcommand,
    error::{ContextKind, ContextValue, ErrorKind},
};
use url::Url;

use crate::supply::Supply;

const HELP: &str = "{about}\n\nUso: {usage}\n\n{all-args}";

#[derive(Debug, Parser)]
#[command(
    name = "traza",
    version,
    about = "Los datos públicos de Colombia en tu navegador. Escribe traza y se abre.",
    override_usage = "traza [COMANDO] [OPCIONES]",
    help_template = HELP,
    subcommand_help_heading = "Comandos",
    disable_help_flag = true,
    disable_help_subcommand = true,
    disable_version_flag = true
)]
pub struct Cli {
    #[command(subcommand)]
    pub command: Option<Command>,
    #[command(flatten)]
    pub options: Options,
}

#[derive(Debug, Subcommand)]
pub enum Command {
    /// Abre Traza con empresas y compras inventadas, sin tocar tu espacio de trabajo
    #[command(help_template = HELP, override_usage = "traza demo [OPCIONES]")]
    Demo,
    /// Crea un enlace de un solo uso para que alguien entre a una instalación compartida
    #[command(name = "enlace", help_template = HELP, override_usage = "traza enlace [PERSONA]")]
    Link {
        /// Nombre o identificador. Si no lo escribes, es para quien administra
        #[arg(value_name = "PERSONA", default_value = "", hide_default_value = true)]
        person: String,
    },
    /// Dice de dónde salen los datos, o lo cambia
    #[command(
        name = "datos",
        help_template = HELP,
        override_usage = "traza datos [MODO] [TABLAS]..."
    )]
    Data {
        /// Apagados, ejemplo, vivo o completos
        #[arg(value_name = "MODO", value_parser = supply)]
        supply: Option<Supply>,
        /// Con completos, las que quieres: pagos, contratos, compras o gasto. Si no, todas
        #[arg(value_name = "TABLAS")]
        tables: Vec<String>,
    },
    /// Manda un correo de prueba, para saber si Traza puede enviar correos
    #[command(name = "correo", help_template = HELP, override_usage = "traza correo <DIRECCIÓN>")]
    Mail {
        #[arg(value_name = "DIRECCIÓN")]
        to: String,
    },
    /// Guarda una copia completa en un archivo
    #[command(name = "copia", help_template = HELP, override_usage = "traza copia [ARCHIVO]")]
    Copy {
        /// Si no lo escribes, queda en la carpeta donde estás
        #[arg(value_name = "ARCHIVO")]
        file: Option<PathBuf>,
    },
    /// Vuelve a una copia. Lo que tenías queda guardado en otra carpeta
    #[command(
        name = "recuperar",
        help_template = HELP,
        override_usage = "traza recuperar <ARCHIVO>"
    )]
    Restore {
        #[arg(value_name = "ARCHIVO")]
        file: PathBuf,
    },
    /// Revisa que tu espacio de trabajo y su historial estén completos
    #[command(name = "revisar", help_template = HELP, override_usage = "traza revisar")]
    Check,
}

#[derive(Debug, Args)]
#[command(next_help_heading = "Opciones")]
pub struct Options {
    /// Carpeta donde Traza guarda todo
    #[arg(long = "carpeta", value_name = "RUTA", global = true, env = "TRAZA_DATA")]
    #[arg(hide_env = true)]
    pub data: Option<PathBuf>,
    /// Puerto en este computador. Si no lo escribes, es el 3000 o el siguiente libre
    #[arg(long = "puerto", short = 'p', value_name = "NÚMERO", global = true, env = "TRAZA_PORT")]
    #[arg(hide_env = true)]
    pub port: Option<u16>,
    /// No abre el navegador
    #[arg(long = "sin-navegador", global = true)]
    pub quiet: bool,
    /// Dirección pública de una instalación compartida, como https://traza.tuempresa.co
    #[arg(long = "origen", value_name = "DIRECCIÓN", global = true, env = "TRAZA_ORIGIN")]
    #[arg(hide_env = true)]
    pub origin: Option<Url>,
    /// Red en la que escucha una instalación compartida, como 0.0.0.0
    #[arg(long = "escucha", value_name = "IP", global = true, env = "TRAZA_BIND")]
    #[arg(hide_env = true)]
    pub bind: Option<IpAddr>,
    /// Solo responde. No hace el trabajo que se repite, para una instalación de reserva
    #[arg(long = "reserva", global = true, env = "TRAZA_STANDBY", hide_env = true)]
    pub standby: bool,
    /// Muestra esta ayuda
    #[arg(long = "ayuda", short = 'h', alias = "help", global = true)]
    #[arg(action = ArgAction::Help)]
    help: Option<bool>,
    /// Muestra la versión
    #[arg(long = "version", short = 'V', action = ArgAction::Version)]
    version: Option<bool>,
}

fn supply(text: &str) -> Result<Supply, String> {
    Supply::parse(text).ok_or_else(|| "desconocido".into())
}

/// Reads the command line. Help, the version and mistakes end the program here.
pub fn read() -> Cli {
    Cli::try_parse().unwrap_or_else(|error| match error.kind() {
        ErrorKind::DisplayHelp | ErrorKind::DisplayVersion => error.exit(),
        _ => {
            eprintln!("{}\nEscribe traza --ayuda para ver lo que puedes pedir.", mistake(&error));
            exit(2)
        }
    })
}

fn mistake(error: &clap::Error) -> String {
    let word = |kind| match error.get(kind) {
        Some(ContextValue::String(text)) => text.clone(),
        Some(ContextValue::Strings(texts)) => texts.join(" y "),
        _ => String::new(),
    };
    let argument = word(ContextKind::InvalidArg);
    match error.kind() {
        ErrorKind::UnknownArgument => format!("Traza no conoce la opción {argument}."),
        ErrorKind::InvalidSubcommand => {
            format!("Traza no conoce el comando {}.", word(ContextKind::InvalidSubcommand))
        }
        ErrorKind::InvalidValue | ErrorKind::ValueValidation => {
            let value = word(ContextKind::InvalidValue);
            if value.is_empty() {
                format!("Falta el valor de {argument}.")
            } else {
                format!("{value} no sirve para {argument}.")
            }
        }
        ErrorKind::MissingRequiredArgument => format!("Falta {argument}."),
        _ => "Traza no entendió esa instrucción.".into(),
    }
}
