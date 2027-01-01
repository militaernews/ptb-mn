"""Checks for the lightweight Argos installation check."""

import builtins

from bot.util import argos_setup


def test_installed_pairs_reads_package_directory_names(tmp_path):
    for name in ("en_ar", "translate-de_en-1_3", "translate-en_fa-1_5", "index.json"):
        entry = tmp_path / name
        if name.endswith(".json"):
            entry.write_text("{}")
        else:
            entry.mkdir()

    assert argos_setup.installed_pairs(tmp_path) == {
        ("en", "ar"),
        ("de", "en"),
        ("en", "fa"),
    }


def test_install_argos_skips_import_when_all_pairs_exist(tmp_path, monkeypatch):
    packages = tmp_path / "packages"
    packages.mkdir()
    for index, (from_code, to_code) in enumerate(argos_setup.ARGOS_PACKAGES):
        name = f"translate-{from_code}_{to_code}-1_{index}" if index == 0 else f"{from_code}_{to_code}"
        (packages / name).mkdir()

    monkeypatch.setattr(argos_setup, "packages_dir", lambda: packages)
    real_import = builtins.__import__

    def fail_on_argos(name, *args, **kwargs):
        if name == "argostranslate" or name.startswith("argostranslate."):
            raise AssertionError("argostranslate should not be imported")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fail_on_argos)
    argos_setup.install_argos_models()
