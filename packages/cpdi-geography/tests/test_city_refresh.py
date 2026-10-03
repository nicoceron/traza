"""Publication durability order under the existing filesystem owner."""

import os
import shutil
from pathlib import Path

import pytest
from test_city_layers import block, publish

from cpdi_geography import CityLayerStore, CityRefreshJournal, city_build, city_durability
from cpdi_object_store import durable


def test_publication_is_durable_and_journaled_before_pruning(tmp_path, monkeypatch):
    root = tmp_path / "retained"
    prior = publish(root, [block(1, -74.08, 4.61, 2)])
    source = tmp_path / "candidate"
    manifest = publish(source, [block(2, -74.08, 4.61, 3)])
    built = root / ".candidate"
    shutil.copytree(
        CityLayerStore(source).revision_dir(manifest.layer_id, manifest.revision_id), built
    )
    events = []
    original_replace = os.replace
    original_directory = durable.sync_directory
    original_file = city_build.sync_file
    original_prune = CityLayerStore._prune

    def replace(source, target):
        events.append(("replace", target.name))
        return original_replace(source, target)

    def directory(path, **kwargs):
        events.append(("directory", path.name))
        return original_directory(path, **kwargs)

    def file(path):
        events.append(("file", path.name))
        return original_file(path)

    def prune(store, layer, **kwargs):
        assert CityRefreshJournal(root).attempts(layer)[0].phase == "published"
        assert store.manifest(layer, prior.revision_id) == prior
        events.append(("prune", layer))
        return original_prune(store, layer, **kwargs)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(city_build, "sync_file", file)
    monkeypatch.setattr(city_build, "sync_directory", directory)
    # Receipts and the pointer are installed by the shared durable primitives.
    monkeypatch.setattr(durable, "sync_directory", directory)
    monkeypatch.setattr(CityLayerStore, "_prune", prune)
    with CityRefreshJournal(root).locked() as journal:
        admission = journal.admit(manifest.layer_id)
        prepared = journal.prepare(admission, manifest, built)
        CityLayerStore(root).publish(
            manifest, built, on_published=lambda: journal.published(prepared)
        )
    pointer = events.index(("replace", "current.json"))
    prune_at = events.index(("prune", manifest.layer_id))
    assert all(
        events.index(("file", name)) < pointer
        for name in ("features.parquet", "tiles.mbtiles", "manifest.json")
    )
    assert ("directory", "revisions") in events[:pointer]
    assert ("directory", manifest.layer_id) in events[pointer + 1 : prune_at]


def test_receipt_temporary_name_removal_is_flushed(tmp_path, monkeypatch):
    events = []
    original_unlink = Path.unlink
    original_sync = durable.sync_directory

    def unlink(path, **kwargs):
        events.append("unlink")
        return original_unlink(path, **kwargs)

    def sync(path, **kwargs):
        events.append("directory")
        return original_sync(path, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    monkeypatch.setattr(durable, "sync_directory", sync)
    target = tmp_path / "receipt.json"
    city_durability.install_bytes(target, b"{}\n")
    assert target.read_bytes() == b"{}\n"
    assert list(tmp_path.iterdir()) == [target]
    assert events == ["directory", "unlink", "directory"]


def test_cleanup_flush_does_not_replace_original_install_error(tmp_path, monkeypatch):
    def link(*args, **kwargs):
        raise OSError("original install failure")

    def sync(path, **kwargs):
        raise OSError("cleanup flush failure")

    monkeypatch.setattr(os, "link", link)
    monkeypatch.setattr(durable, "sync_directory", sync)
    with pytest.raises(OSError, match="original install failure"):
        city_durability.install_bytes(tmp_path / "receipt.json", b"{}\n")
    assert list(tmp_path.iterdir()) == []
