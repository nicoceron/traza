"""Adapter exports and an isolated package import without a releases checkout."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import cpdi_source_socrata as adapter
from cpdi_source_socrata import procurement_semantics as procurement


def test_adapter_keeps_procurement_behind_its_public_root():
    package_root = Path(procurement.__file__).parents[2]
    manifest = tomllib.loads((package_root / "package.toml").read_text())
    assert set(manifest["public_modules"]) == {
        "cpdi_source_socrata",
        "cpdi_source_socrata.company_directory",
        "cpdi_source_socrata.agricultural_semantics",
        "cpdi_source_socrata.company_procurement",
    }
    assert "cpdi_source_socrata.procurement_semantics" not in manifest["public_modules"]
    assert "P01" in manifest["depends_on"]
    for public, internal in {
        "export_procurement_contracts": "export_procurement_contracts",
        "export_procurement_mappings": "export_procurement_mappings",
        "validate_contract_count": "validate_contract_count",
        "validate_procurement_join": "validate_procurement_join",
        "PROCUREMENT_CONTRACT_DOCUMENT": "CONTRACT_DOCUMENT",
        "PROCUREMENT_CONTRACTS_SOURCE": "CONTRACTS_SOURCE",
        "PROCUREMENT_MAX_KEY_GROUPS": "MAX_KEY_GROUPS",
        "PROCUREMENT_PROCESS_DOCUMENT": "PROCESS_DOCUMENT",
        "PROCUREMENT_PROCESSES_SOURCE": "PROCESSES_SOURCE",
        "PROCUREMENT_SCHEMA_PINS": "SCHEMA_PINS",
        "PROCUREMENT_VERSION": "VERSION",
        "procurement_canonical_json_bytes": "canonical_json_bytes",
        "procurement_schema_fingerprint": "schema_fingerprint",
    }.items():
        assert public in adapter.__all__
        assert getattr(adapter, public) is getattr(procurement, internal)


def test_ui_records_are_distinct_json_serializable_and_exactly_source_bound():
    mappings = procurement.export_procurement_mappings()
    assert json.loads(json.dumps(mappings, allow_nan=False)) == mappings
    assert len(mappings) == 7
    assert len({item["mapping_id"] for item in mappings}) == 7
    contract = procurement.export_procurement_contracts()
    allowed = {procurement.CONTRACTS_SOURCE: {"id_contrato", "fecha_de_firma"}}
    for join in contract["joins"]:
        for side in ("left", "right"):
            bound = join[side]
            allowed.setdefault(bound["source_identity"], set()).add(bound["field"])
    for record in mappings:
        assert {"mapping_id", "source_identity", "grain", "fields", "warnings", "status"} <= set(
            record
        )
        assert record["grain"] and record["warnings"]
        assert not record["canonical_company_identity"]
        assert not record["whole_resource_semantic_approval"]
        for field in record["fields"]:
            assert {"source", "target", "rule"} <= set(field)
            assert field["source"] in allowed[record["source_identity"]]
            assert field["target"] and field["rule"]
    count = [m for m in mappings if m["kind"] == "contract_signature_count"]
    membership = [m for m in mappings if m["kind"] == "supplier_account_membership"]
    assert len(count) == 1 and len(membership) == 2
    assert count[0]["mapping_id"] == "secop2-contract-signature-count/1"
    assert count[0]["fields"][0]["unit"] == "distinct_contract_count"
    assert {m["source_identity"] for m in membership} == set(procurement.SCHEMA_PINS)
    assert {m["fields"][0]["source"] for m in membership} == {"codigo_proveedor", "codigoproveedor"}
    for record in mappings:
        if record["kind"] == "portfolio_join_review":
            assert record["status"] == "review_only"
        elif record["kind"] == "process_join_rejected":
            assert record["status"] == "rejected_namespace_unproven"
        else:
            assert record["status"] == "executable_partition_guard"


def test_export_mutation_does_not_change_contracts_or_future_ui_records():
    before = procurement.export_procurement_mappings()
    changed = procurement.export_procurement_mappings()
    changed[0]["fields"].clear()
    changed[0]["evidence_receipts"][0]["url"] = "synthetic"
    assert procurement.export_procurement_mappings() == before
    assert procurement.export_procurement_contracts()["evidence_receipts"][0]["url"] != "synthetic"


def test_installed_adapter_wheel_imports_without_releases_checkout(tmp_path):
    package_root = Path(procurement.__file__).parents[2]
    wheel_dir = tmp_path / "wheels"
    stage = tmp_path / "installed"
    subprocess.run(
        [
            "uv",
            "build",
            "--offline",
            "--wheel",
            str(package_root),
            "--out-dir",
            str(wheel_dir),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    (wheel,) = wheel_dir.glob("cpdi_source_socrata-*.whl")
    # Install only this wheel; its declared P01 dependency is supplied by the
    # test interpreter, not by a release checkout or an undeclared source path.
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--offline",
            "--no-deps",
            "--python",
            sys.executable,
            "--target",
            str(stage),
            str(wheel),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    # -I removes cwd/PYTHONPATH; the installed wheel wins over editable installs.
    # Fail even on attempted dynamic imports, not just static import strings.
    script = """
import importlib.abc
import importlib.util
import json
import sys
from pathlib import Path

class NoReleases(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'releases' or fullname.startswith('releases.'):
            raise AssertionError('adapter attempted a releases import')

assert importlib.util.find_spec('releases') is None
sys.meta_path.insert(0, NoReleases())
sys.path.insert(0, sys.argv[1])
from cpdi_source_socrata import procurement_semantics as module
import cpdi_source_socrata as public
assert public.export_procurement_contracts is module.export_procurement_contracts
assert public.export_procurement_mappings is module.export_procurement_mappings
assert public.validate_procurement_join is module.validate_procurement_join
assert public.validate_contract_count is module.validate_contract_count
assert Path(module.__file__).is_relative_to(Path(sys.argv[1]))
assert len(module.export_procurement_mappings()) == 7
assert len(module.export_procurement_contracts()['joins']) == 3
result = module.validate_procurement_join(
    join_id='secop2-contract-portfolio/1', left_source=module.CONTRACTS_SOURCE,
    right_source=module.PROCESSES_SOURCE, left_key='proceso_de_compra',
    right_key='id_del_portafolio', left_groups=[], right_groups=[], evidence={})
assert result['issue_codes'] == ['PORTFOLIO_NAMESPACE_BRIDGE_REVIEW_REQUIRED']
assert module.canonical_json_bytes({'b': 1, 'a': 'ñ'}) == '{"a":"ñ","b":1}'.encode()
assert not any(name == 'releases' or name.startswith('releases.') for name in sys.modules)
print(json.dumps({'isolated_package': True, 'mapping_records': 7, 'review_gate': 'preserved'}))
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", script, str(stage)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    assert json.loads(result.stdout)["isolated_package"] is True


def test_guard_module_uses_only_its_declared_contracts_dependency(tmp_path):
    # P01 owns serialization; the source guard must use its public interface.
    module_path = tmp_path / "procurement_semantics.py"
    shutil.copyfile(procurement.__file__, module_path)
    script = """
import importlib.abc, importlib.util, sys

class OnlyContracts(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'releases' or fullname.startswith('releases.'):
            raise AssertionError('guard attempted a releases import')
        if fullname.startswith('cpdi_') and not (
            fullname == 'cpdi_contracts' or fullname.startswith('cpdi_contracts.')
        ):
            raise AssertionError('guard attempted an undeclared workspace dependency')

assert importlib.util.find_spec('releases') is None
sys.meta_path.insert(0, OnlyContracts())
spec = importlib.util.spec_from_file_location('standalone_procurement', sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
assert len(module.export_procurement_mappings()) == 7
import cpdi_contracts
assert module.canonical_json_hash is cpdi_contracts.canonical_json_hash
assert not any(n == 'releases' or n.startswith('releases.') for n in sys.modules)
"""
    subprocess.run(
        [sys.executable, "-I", "-c", script, str(module_path)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
