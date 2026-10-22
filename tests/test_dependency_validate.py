# SPDX-FileCopyrightText: 2026 Espressif Systems (Shanghai) CO LTD
# SPDX-License-Identifier: Apache-2.0
import hashlib
import json

import pytest

from idf_component_manager.dependencies import dependency_validate
from idf_component_tools.errors import FetchingError
from idf_component_tools.hash_tools.calculate import hash_dir
from idf_component_tools.hash_tools.constants import CHECKSUMS_FILENAME, HASH_FILENAME
from idf_component_tools.manifest import SolvedComponent
from idf_component_tools.sources import WebServiceSource
from idf_component_tools.utils import ComponentVersion


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _build_component(root, files, extra_files=None):
    """Create a component directory with the given files and a matching CHECKSUMS.json."""
    (root / 'idf_component.yml').write_text(
        '## IDF Component Manager Manifest File\nversion: "1.0.0"\n'
    )
    checksums = {'files': []}
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        checksums['files'].append({
            'path': name,
            'hash': _sha256(path),
            'size': path.stat().st_size,
        })
    for name, content in (extra_files or {}).items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    (root / CHECKSUMS_FILENAME).write_text(json.dumps(checksums))


def _honest_hash(root):
    """Compute the component hash the same way validate_hash_eq_hashdir does."""
    from idf_component_tools.manager import ManifestManager

    manifest = ManifestManager(root, 'test').load()
    exclude_set = set(manifest.exclude_set)
    exclude_set.add(f'**/{HASH_FILENAME}')
    exclude_set.add(f'**/{CHECKSUMS_FILENAME}')

    return hash_dir(
        root,
        use_gitignore=manifest.use_gitignore,
        include=manifest.include_set,
        exclude=exclude_set,
        exclude_default=False,
    )


@pytest.fixture
def component():
    source = WebServiceSource(registry_url='https://components.espressif.com/api')
    return SolvedComponent(
        name='espressif/cmp',
        component_hash='0' * 64,
        source=source,
        version=ComponentVersion('1.0.0'),
    )


def test_extra_unlisted_file_rejected(component, tmp_path):
    """Regression test: extra files not listed in CHECKSUMS.json must not pass validation.

    The hash recorded in the lock file must match the hash of the downloaded tree, not only
    the hashes of the files listed in CHECKSUMS.json.
    """
    root = tmp_path / 'espressif__cmp'
    root.mkdir()
    _build_component(root, {'CMakeLists.txt': 'cmake_minimum_required(VERSION 3.16)\n'})
    component.component_hash = _honest_hash(root)
    (root / 'project_include.cmake').write_text('# extra file not listed in CHECKSUMS.json\n')

    with pytest.raises(FetchingError):
        dependency_validate(component, str(root))


def test_honest_tree_passes(component, tmp_path):
    root = tmp_path / 'espressif__cmp'
    root.mkdir()
    _build_component(root, {'CMakeLists.txt': 'cmake_minimum_required(VERSION 3.16)\n'})
    component.component_hash = _honest_hash(root)

    dependency_validate(component, str(root))


def test_listed_file_tamper_rejected(component, tmp_path):
    """Files listed in CHECKSUMS.json must continue to be validated (pre-existing behavior)."""
    root = tmp_path / 'espressif__cmp'
    root.mkdir()
    _build_component(root, {'CMakeLists.txt': 'cmake_minimum_required(VERSION 3.16)\n'})
    component.component_hash = _honest_hash(root)
    (root / 'CMakeLists.txt').write_text('tampered\n')

    with pytest.raises(FetchingError):
        dependency_validate(component, str(root))


def test_lock_hash_mismatch_rejected(component, tmp_path):
    """The tree must match the hash recorded in the lock file even without extra files."""
    root = tmp_path / 'espressif__cmp'
    root.mkdir()
    _build_component(root, {'CMakeLists.txt': 'cmake_minimum_required(VERSION 3.16)\n'})
    component.component_hash = 'f' * 64

    with pytest.raises(FetchingError):
        dependency_validate(component, str(root))
