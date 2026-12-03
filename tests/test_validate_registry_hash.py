# SPDX-FileCopyrightText: 2026 Espressif Systems (Shanghai) CO LTD
# SPDX-License-Identifier: Apache-2.0
import pytest

from idf_component_tools.hash_tools.calculate import hash_all_files
from idf_component_tools.hash_tools.constants import CHECKSUMS_FILENAME, HASH_FILENAME
from idf_component_tools.hash_tools.errors import HashNotEqualError
from idf_component_tools.hash_tools.legacy_registry_hashes import LEGACY_REGISTRY_HASHES
from idf_component_tools.hash_tools.validate import (
    legacy_registry_hash_key,
    validate_registry_hash_eq_downloaded_files,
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
    validate_registry_hash_eq_downloaded_files(
        component, hash_all_files(component), name=NAME, version=VERSION
    )


def test_unknown_hash_rejected(component):
    with pytest.raises(HashNotEqualError):
        validate_registry_hash_eq_downloaded_files(component, 'b' * 64, name=NAME, version=VERSION)


def test_legacy_hash_passes(component, monkeypatch):
    monkeypatch.setitem(
        LEGACY_REGISTRY_HASHES,
        legacy_registry_hash_key(NAME, VERSION, LEGACY_HASH),
        hash_all_files(component),
    )

    validate_registry_hash_eq_downloaded_files(component, LEGACY_HASH, name=NAME, version=VERSION)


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
        validate_registry_hash_eq_downloaded_files(
            component, LEGACY_HASH, name=name, version=version
        )


@pytest.mark.parametrize(
    'name, version, stored_hash, files_hash',
    [
        # The registry stored the same hash for both versions, but their archives differ
        (
            'esphome/dlms_parser',
            '2.2.1',
            # pragma: allowlist nextline secret
            'affd8d7e26ed01882d93690066dcf458e5252d806ed304206ab5dd78de36d864',
            # pragma: allowlist nextline secret
            '3c194179af5c58ed4e604ec562bdf6f370328b4e423a29175ae592c47fa9b861',
        ),
        (
            'esphome/dlms_parser',
            '2.2.2',
            # pragma: allowlist nextline secret
            'affd8d7e26ed01882d93690066dcf458e5252d806ed304206ab5dd78de36d864',
            # pragma: allowlist nextline secret
            '6236a7fb11d183960c4b8086d07d059765a2073315bdceb904e4c685367b9853',
        ),
        (
            'dejinchen/esp_matter',
            '1.4.2~1',
            # pragma: allowlist nextline secret
            '44bad777b589941d4951d6874a7348fd2bc394a2c7d29f8ab0d5c868d225892a',
            # pragma: allowlist nextline secret
            '3bedc0ed7226e53de927627b12993125162f54a3badfc4699357fb7c92d8b88a',
        ),
    ],
)
def test_real_legacy_entry(name, version, stored_hash, files_hash):
    key = legacy_registry_hash_key(name, version, stored_hash)

    assert LEGACY_REGISTRY_HASHES[key] == files_hash


def test_downloaded_checksums_file_ignored(component):
    expected_hash = hash_all_files(component)
    _write(component, {CHECKSUMS_FILENAME: '{"files": []}'})

    validate_registry_hash_eq_downloaded_files(component, expected_hash, name=NAME, version=VERSION)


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
        validate_registry_hash_eq_downloaded_files(
            component, expected_hash, name=NAME, version=VERSION
        )


@pytest.mark.parametrize('changed_file', ['CMakeLists.txt', 'examples/hello/main.c'])
def test_modified_file_rejected(component, changed_file):
    expected_hash = hash_all_files(component)
    _write(component, {changed_file: 'include(evil.cmake)\n'})

    with pytest.raises(HashNotEqualError):
        validate_registry_hash_eq_downloaded_files(
            component, expected_hash, name=NAME, version=VERSION
        )


@pytest.mark.parametrize(
    'link, target',
    [
        # hash_dir skips links to directories
        ('alias', 'examples'),
        ('link.c', 'CMakeLists.txt'),
    ],
)
def test_symlink_rejected(component, link, target):
    expected_hash = hash_all_files(component)
    (component / link).symlink_to(target)

    with pytest.raises(HashNotEqualError, match=f'symbolic link "{link}"'):
        validate_registry_hash_eq_downloaded_files(
            component, expected_hash, name=NAME, version=VERSION
        )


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
        validate_registry_hash_eq_downloaded_files(root, expected_hash, name=NAME, version=VERSION)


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
        validate_registry_hash_eq_downloaded_files(root, expected_hash, name=NAME, version=VERSION)
