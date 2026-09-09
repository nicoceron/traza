"""Deterministic bounded parser runtime."""

from cpdi_parsers.archive import ArchiveParser
from cpdi_parsers.documents import PdfMetadataParser, TextDocumentParser, XmlDdiParser
from cpdi_parsers.models import ParseExecutionState, ParserSelection
from cpdi_parsers.normalization import (
    ColumnNameMapping,
    normalize_column_name,
    normalize_column_names,
)
from cpdi_parsers.registry import ParserRegistry
from cpdi_parsers.sdmx import SdmxStructureLimits, inspect_sdmx_structure
from cpdi_parsers.service import ParseService
from cpdi_parsers.spatial import GeoJsonArcGisParser, SpatialFileParser
from cpdi_parsers.tabular import (
    DelimitedTextParser,
    JsonParser,
    ParquetParser,
    SpreadsheetParser,
)


def default_parser_registry(*, spatial_file_handler=None) -> ParserRegistry:
    return ParserRegistry(
        [
            ArchiveParser(),
            DelimitedTextParser(),
            GeoJsonArcGisParser(),
            JsonParser(),
            ParquetParser(),
            PdfMetadataParser(),
            SpatialFileParser(spatial_file_handler),
            SpreadsheetParser(),
            TextDocumentParser(),
            XmlDdiParser(),
        ]
    )


__all__ = [
    "ArchiveParser",
    "ColumnNameMapping",
    "DelimitedTextParser",
    "GeoJsonArcGisParser",
    "JsonParser",
    "ParquetParser",
    "ParseExecutionState",
    "ParseService",
    "ParserRegistry",
    "ParserSelection",
    "PdfMetadataParser",
    "SdmxStructureLimits",
    "SpatialFileParser",
    "SpreadsheetParser",
    "TextDocumentParser",
    "XmlDdiParser",
    "default_parser_registry",
    "inspect_sdmx_structure",
    "normalize_column_name",
    "normalize_column_names",
]
