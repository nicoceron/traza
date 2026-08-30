from __future__ import annotations

import unittest

from evidence_catalog.build_catalog import (
    combine_types,
    infer_scalar_type,
    iter_row_collections,
    normalize_row,
)


class TypeInferenceTests(unittest.TestCase):
    def test_leading_zero_is_code_not_number(self) -> None:
        self.assertEqual(infer_scalar_type("05001"), "digit_code")

    def test_common_types_are_observed_from_values(self) -> None:
        self.assertEqual(infer_scalar_type("2026-08-26"), "date")
        self.assertEqual(infer_scalar_type("https://datos.gov.co/x"), "url")
        self.assertEqual(infer_scalar_type("person@example.org"), "email")
        self.assertEqual(combine_types(["1", "2.5", None])[0], "decimal")

    def test_mixed_values_stay_mixed(self) -> None:
        self.assertEqual(combine_types(["abc", "2026-08-26"])[0], "mixed")


class RowDiscoveryTests(unittest.TestCase):
    def test_only_explicit_row_containers_are_tables(self) -> None:
        value = {
            "metadata": {"fields": [{"name": "not_a_row"}]},
            "layers": [{"rows": [{"x": 1}, {"x": 2}]}],
        }
        found = list(iter_row_collections(value))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0][0], ("layers", "0", "rows"))

    def test_arcgis_attributes_are_the_observed_row(self) -> None:
        self.assertEqual(
            normalize_row({"attributes": {"code": "05"}, "geometry": {"x": 1}}),
            {"code": "05", "__source_geometry__": {"x": 1}},
        )

    def test_array_rows_use_positions_not_claimed_headers(self) -> None:
        self.assertEqual(
            normalize_row(["Antioquia", "05"]),
            {"position_0001": "Antioquia", "position_0002": "05"},
        )

    def test_tab_delimited_rows_use_positions(self) -> None:
        self.assertEqual(
            normalize_row("Directorio\tSecuencia\tArea"),
            {
                "position_0001": "Directorio",
                "position_0002": "Secuencia",
                "position_0003": "Area",
            },
        )

    def test_html_snippets_remain_non_tabular(self) -> None:
        self.assertIsNone(normalize_row("<html>\t<body>"))


if __name__ == "__main__":
    unittest.main()
