# SPDX-FileCopyrightText: 2026 Espressif Systems (Shanghai) CO LTD
# SPDX-License-Identifier: Apache-2.0
import pytest

from idf_component_tools.hash_tools.calculate import hash_all_files
from idf_component_tools.hash_tools.constants import CHECKSUMS_FILENAME, HASH_FILENAME
from idf_component_tools.hash_tools.errors import HashNotEqualError
from idf_component_tools.hash_tools.legacy_registry_hashes import LEGACY_REGISTRY_HASHES
from idf_component_tools.hash_tools.validate import (
    legacy_registry_hash_key,
    validate_registry_hash,
)

LEGACY_HASH = 'a' * 64
NAME = 'espressif/cmp'
VERSION = '1.0.0'


def _write(root, files):
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


@pytest.fixture
def component(tmp_path):
    """Component whose archive contains files that its manifest excludes."""
    root = tmp_path / 'cmp'
    _write(
        root,
        {
            'idf_component.yml': 'version: "1.0.0"\nfiles:\n  exclude:\n    - "examples/**/*"\n',
            'CMakeLists.txt': 'idf_component_register()\n',
            'examples/hello/main.c': 'int main(void) { return 0; }\n',
        },
    )
    return root


def test_hash_of_every_file_passes(component):
    validate_registry_hash(component, hash_all_files(component), name=NAME, version=VERSION)


def test_unknown_hash_rejected(component):
    with pytest.raises(HashNotEqualError):
        validate_registry_hash(component, 'b' * 64, name=NAME, version=VERSION)


def test_legacy_hash_passes(component, monkeypatch):
    monkeypatch.setitem(
        LEGACY_REGISTRY_HASHES,
        legacy_registry_hash_key(NAME, VERSION, LEGACY_HASH),
        hash_all_files(component),
    )

    validate_registry_hash(component, LEGACY_HASH, name=NAME, version=VERSION)


@pytest.mark.parametrize(
    'name, version',
    [
        # versions that differ only in files the stored hash doesn't cover share that hash
        (NAME, '1.0.1'),
        ('espressif/other', VERSION),
        ('other/cmp', VERSION),
    ],
)
def test_legacy_hash_only_for_its_component_version(component, monkeypatch, name, version):
    monkeypatch.setitem(
        LEGACY_REGISTRY_HASHES,
        legacy_registry_hash_key(NAME, VERSION, LEGACY_HASH),
        hash_all_files(component),
    )

    with pytest.raises(HashNotEqualError):
        validate_registry_hash(component, LEGACY_HASH, name=name, version=version)


def test_downloaded_checksums_file_ignored(component):
    expected_hash = hash_all_files(component)
    _write(component, {CHECKSUMS_FILENAME: '{"files": []}'})

    validate_registry_hash(component, expected_hash, name=NAME, version=VERSION)


@pytest.mark.parametrize(
    'extra_file',
    [
        'project_include.cmake',
        # excluded by the manifest
        'examples/project_include.cmake',
        # excluded by default
        'build/evil.c',
        # only the root CHECKSUMS.json is skipped
        HASH_FILENAME,
        f'src/{CHECKSUMS_FILENAME}',
        f'src/{HASH_FILENAME}',
    ],
)
def test_extra_file_rejected(component, extra_file):
    expected_hash = hash_all_files(component)
    _write(component, {extra_file: '# injected\n'})

    with pytest.raises(HashNotEqualError):
        validate_registry_hash(component, expected_hash, name=NAME, version=VERSION)


@pytest.mark.parametrize('changed_file', ['CMakeLists.txt', 'examples/hello/main.c'])
def test_modified_file_rejected(component, changed_file):
    expected_hash = hash_all_files(component)
    _write(component, {changed_file: 'include(evil.cmake)\n'})

    with pytest.raises(HashNotEqualError):
        validate_registry_hash(component, expected_hash, name=NAME, version=VERSION)


def test_file_at_excluded_path_rejected(tmp_path):
    """A file added at a path that the manifest excludes must not pass."""
    root = tmp_path / 'cmp'
    _write(
        root,
        {
            'idf_component.yml': 'version: "1.0.0"\nfiles:\n  exclude:\n    - "examples/**/*"\n',
            'CMakeLists.txt': 'idf_component_register()\n',
        },
    )
    expected_hash = hash_all_files(root)
    _write(root, {'examples/project_include.cmake': '# injected\n'})

    with pytest.raises(HashNotEqualError):
        validate_registry_hash(root, expected_hash, name=NAME, version=VERSION)


def test_file_hidden_by_gitignore_rejected(tmp_path):
    """The downloaded .gitignore files must not decide which files are checked."""
    root = tmp_path / 'cmp'
    _write(
        root,
        {
            'idf_component.yml': 'version: "1.0.0"\nfiles:\n  use_gitignore: true\n',
            'CMakeLists.txt': 'idf_component_register(SRC_DIRS src)\n',
            'src/led.c': 'void led_on(void) {}\n',
        },
    )
    expected_hash = hash_all_files(root)
    _write(
        root, {'src/.gitignore': '.gitignore\nevil.c\n', 'src/evil.c': 'void backdoor(void) {}\n'}
    )

    with pytest.raises(HashNotEqualError):
        validate_registry_hash(root, expected_hash, name=NAME, version=VERSION)
