#!/usr/bin/env python3
"""Recover the published 2009 SIEAT thematic structure and DANE indicator catalog."""

from __future__ import annotations

import gzip
import json
from pathlib import Path


SOURCE_URL = "https://www.dane.gov.co/files/planificacion/fortalecimiento/cuadernillo/Instrumentos_fortalecimiento_SEN.pdf"
SOURCE_TITLE = "Instrumentos para el Fortalecimiento del Sistema Estadístico Nacional"
SOURCE_DATE = "2009"
OUTPUT = Path("dane-sieat-historical-catalog.jsonl.gz")


def rows_for(sector: str, theme: str, subthemes: list[str]) -> list[dict]:
    return [{"Sector": sector, "Tema": theme, "Subtema": subtheme} for subtheme in subthemes]


TERRITORIAL_STRUCTURE = [
    *rows_for("Cultura", "Eventos y actividades", ["Eventos y actividades"]),
    *rows_for("Cultura", "Infraestructura", ["Infraestructura"]),
    *rows_for("Cultura", "Recurso humano", ["Recurso humano"]),
    *rows_for("Deporte", "Eventos y actividades", ["Eventos y actividades"]),
    *rows_for("Deporte", "Infraestructura", ["Infraestructura"]),
    *rows_for("Deporte", "Recurso humano", ["Recurso humano"]),
    *rows_for("Económico", "Agropecuario", ["Actividad acuícola", "Agrícola", "Apoyo y financiamiento del sector", "Medidas zoosanitarias y fitosanitarias", "Pecuario", "Plantaciones forestales"]),
    *rows_for("Económico", "Hacienda pública", ["Capacidad de endeudamiento y sostenibilidad de la deuda", "Gastos", "Ingresos"]),
    *rows_for("Económico", "Industria y comercio", ["Industria y comercio"]),
    *rows_for("Educación", "Calidad", ["Eficiencia administrativa", "Evaluación por competencias", "Infraestructura", "Infraestructura - recursos para el aprendizaje", "Infraestructura - bienestar", "Ingreso a la educación superior", "Recurso humano", "Tecnologías de la información y las telecomunicaciones (TIC)"]),
    *rows_for("Educación", "Cobertura", ["Educación formal regular", "Educación superior"]),
    *rows_for("Educación", "Eficiencia", ["Educación formal regular"]),
    *rows_for("Gobierno", "Atención y prevención de desastres", ["Atención y prevención de desastres"]),
    *rows_for("Gobierno", "Desarrollo comunitario y fortalecimiento institucional", ["Desarrollo comunitario y fortalecimiento institucional"]),
    *rows_for("Gobierno", "Minorías y género", ["Minorías étnicas", "Mujer"]),
    *rows_for("Gobierno", "Población vulnerable", ["Adulto mayor", "Desplazamiento"]),
]


def indicators(sector: str, theme: str, subtheme: str, names: list[str]) -> list[dict]:
    return [{"Sector": sector, "Tema": theme, "Subtema": subtheme, "Nombre del indicador": name} for name in names]


DANE_INDICATORS = [
    *indicators("Población", "Tamaño y distribución", "Distribución espacial", ["Densidad poblacional, por área.", "Distribución de la población, por área."]),
    *indicators("Población", "Estructura de la población", "Composición", ["Distribución de la población por grupos de edad quinquenales.", "Distribución de la población por grupos de edad quinquenales y sexo.", "Distribución de la población por sexo.", "Índice de masculinidad.", "Razón o relación de dependencia demográfica."]),
    *indicators("Población", "Dinámica poblacional", "Fecundidad", ["Tasa bruta de fecundidad.", "Tasa de fecundidad por edad específica.", "Razón niños mujeres.", "Tasa bruta de natalidad."]),
    *indicators("Población", "Dinámica poblacional", "Mortalidad", ["Tasa bruta de mortalidad.", "Esperanza de vida al nacer, por sexo.", "Tasa de mortalidad infantil.", "Tasa de mortalidad infantil, por sexo.", "Razón de mortalidad materna.", "Tasa de mortalidad por edad específica."]),
    *indicators("Población", "Organización familiar", "Estado conyugal", ["Distribución de la población por estado conyugal."]),
    *indicators("Población", "Organización familiar", "Parentesco", ["Distribución de la población por parentesco con el jefe de hogar."]),
    *indicators("Vivienda", "Tamaño y distribución", "Distribución espacial", ["Distribución de viviendas por área.", "Distribución de viviendas por número de hogares."]),
    *indicators("Vivienda", "Características", "Tipo y condición", ["Personas por vivienda.", "Distribución de viviendas por condición de ocupación.", "Distribución de viviendas por tipo."]),
    *indicators("Vivienda", "Hogar", "Tamaño y distribución", ["Distribución de hogares por área."]),
    *indicators("Vivienda", "Hogar", "Espacio", ["Hogares por vivienda.", "Personas por hogar."]),
    *indicators("Educación", "Educación de la población", "Analfabetismo", ["Tasa de analfabetismo.", "Tasa de analfabetismo, por sexo.", "Tasa de analfabetismo, por grupos de edad.", "Tasa de analfabetismo, por áreas."]),
    *indicators("Educación", "Educación de la población", "Participación escolar", ["Proporción de asistencia bruta.", "Proporción de asistencia bruta, por sexo.", "Proporción de asistencia bruta, por áreas.", "Proporción de asistencia bruta, por nivel educativo."]),
    *indicators("Educación", "Educación de la población", "Nivel educativo", ["Nivel de estudio alcanzado por la población, por sexo.", "Nivel de estudio alcanzado por la población, por grupos de edad."]),
    *indicators("Educación", "Cobertura", "Educación formal regular", ["Tasa de cobertura bruta.", "Tasa de cobertura bruta, por sexo.", "Tasa de cobertura bruta, por nivel educativo.", "Tasa de cobertura bruta, por nivel educativo y sexo.", "Tasa de cobertura neta."]),
    *indicators("Educación", "Eficiencia", "Educación formal regular", ["Tasa de aprobación anual.", "Tasa de aprobación anual, por nivel educativo.", "Tasa de aprobación anual, por sector.", "Tasa de aprobación anual, por sexo.", "Tasa anual de reprobados.", "Tasa anual de reprobados, por nivel educativo.", "Tasa anual de reprobados, por sector.", "Tasa de deserción intra-anual."]),
    *indicators("Educación", "Calidad", "Eficiencia administrativa", ["Relación alumnos - establecimiento educativo.", "Relación alumnos - docente, por nivel educativo.", "Relación administrativo - establecimiento educativo.", "Relación alumnos - administrativo."]),
    *indicators("Educación", "Calidad", "Recurso humano", ["Personal docente, por nivel de formación."]),
    *indicators("Servicios públicos domiciliarios", "Energía eléctrica", "Cobertura", ["Cobertura energía eléctrica."]),
    *indicators("Servicios públicos domiciliarios", "Acueducto", "Cobertura", ["Cobertura acueducto."]),
    *indicators("Servicios públicos domiciliarios", "Alcantarillado", "Cobertura", ["Cobertura alcantarillado."]),
    *indicators("Económico", "Precios", "Precios al consumidor", ["Índice de Precios al Consumidor."]),
    *indicators("Calidad de vida", "Pobreza e ingreso", "Pobreza", ["Índice de Necesidades Básicas Insatisfechas."]),
]


def dataset_record(dataset_id: str, table_title: str, rows: list[dict], pages: str, coverage_note: str) -> dict:
    return {
        "record_type": "historical_pdf_table",
        "dataset_group": "sieat_historical_catalog",
        "dataset_id": dataset_id,
        "source_url": SOURCE_URL,
        "ok": True,
        "metadata": {
            "source_title": SOURCE_TITLE,
            "source_date": SOURCE_DATE,
            "table_title": table_title,
            "printed_pages": pages,
            "headers": list(rows[0]),
            "row_count": len(rows),
            "sectors": sorted({row["Sector"] for row in rows}),
            "coverage_note": coverage_note,
        },
        "rows": rows[:3],
    }


def main() -> None:
    records = [
        dataset_record(
            "sieat:2009:territorial-thematic-structure",
            "Tabla 1. Estructura temática del módulo territorial del SIEAT",
            TERRITORIAL_STRUCTURE,
            "32-33",
            "Complete thematic hierarchy published in this table; it does not contain indicator values.",
        ),
        dataset_record(
            "sieat:2009:dane-indicator-catalog",
            "Tabla 2. Estructura temática del módulo DANE",
            DANE_INDICATORS,
            "33-35",
            "The publication preserves 60 named DANE-module indicators. DANE separately reported 511 indicators identified across both SIEAT modules in 2009; this table is therefore a documented subset, not the full lost catalog.",
        ),
    ]
    with gzip.open(OUTPUT, "wt", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(json.dumps({"datasets": len(records), "territorial_structure_rows": len(TERRITORIAL_STRUCTURE), "published_indicator_rows": len(DANE_INDICATORS), "sample_rows": sum(len(record["rows"]) for record in records), "output": str(OUTPUT.resolve())}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
