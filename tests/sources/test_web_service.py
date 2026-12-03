# SPDX-FileCopyrightText: 2022-2026 Espressif Systems (Shanghai) CO LTD
# SPDX-License-Identifier: Apache-2.0

import filecmp
import os
import shutil
from pathlib import Path

import pytest

from idf_component_manager.dependencies import dependency_validate
from idf_component_tools.archive_tools import ArchiveError, pack_archive
from idf_component_tools.errors import FetchingError
from idf_component_tools.hash_tools.calculate import hash_all_files
from idf_component_tools.hash_tools.checksums import ChecksumsManager
from idf_component_tools.hash_tools.constants import CHECKSUMS_FILENAME
from idf_component_tools.hash_tools.legacy_registry_hashes import LEGACY_REGISTRY_HASHES
from idf_component_tools.hash_tools.validate import legacy_registry_hash_key
from idf_component_tools.manifest import SolvedComponent
from idf_component_tools.sources import WebServiceSource
from idf_component_tools.sources.web_service import download_archive, download_file
from idf_component_tools.utils import ComponentVersion
from tests.network_test_utils import use_vcr_or_real_env


class TestComponentWebServiceSource:
    # pragma: allowlist nextline secret
    EXAMPLE_HASH = '73d986e009065f182c10bcb6a45db3d6eda9498f8930654af2653f8a938cd801'
    # pragma: allowlist nextline secret
    LOCALHOST_HASH = '02d9269ed8690352e6bfc5f6a6c60e859fa6cbfc56efe75a1199b35bdd6c54c8'
    # pragma: allowlist nextline secret
    CMP_HASH = '15a658f759a13f1767ca3810cd822e010aba1e36b3a980d140cc5e80e823f422'
    # component_hash of test_component_manager/cmp@1.0.1 in test_fetch_webservice.yaml
    # pragma: allowlist nextline secret
    CMP_1_0_1_HASH = 'f441dcb07bbd33207517672e45dbb9eac365ca23a2926ab2b57d24eeadd9c56a'

    def test_cache_path(self):
        source = WebServiceSource(registry_url='https://example.com/api')
        component = SolvedComponent(
            name='cmp',
            version=ComponentVersion('1.0.0'),
            source=source,
            component_hash=self.CMP_HASH,
        )
        assert source.component_cache_path(component).endswith(
            f'service_{self.EXAMPLE_HASH[:8]}/espressif__cmp_1.0.0_{self.CMP_HASH[:8]}'
        )

    # If you re-record this cassette, make sure the file downloaded only once
    @use_vcr_or_real_env('tests/fixtures/vcr_cassettes/test_fetch_webservice.yaml')
    @pytest.mark.network
    def test_download(self, monkeypatch, release_component_path, tmp_path):
        original_registry = os.getenv('IDF_COMPONENT_REGISTRY_URL', 'http://localhost:5000')
        monkeypatch.setenv('IDF_COMPONENT_REGISTRY_URL', 'http://example.com')

        cache_dir = str(tmp_path / 'cache')
        monkeypatch.setenv('IDF_COMPONENT_CACHE_PATH', cache_dir)

        source = WebServiceSource(
            registry_url=original_registry,  # use a different registry_url for testing
            system_cache_path=cache_dir,
        )
        cmp = SolvedComponent(
            name='test_component_manager/cmp',
            version=ComponentVersion('1.0.1'),
            source=source,
            component_hash=self.CMP_1_0_1_HASH,
        )

        download_path = str(tmp_path / 'test_download')
        local_path = source.download(cmp, download_path)  # first download shall download something

        assert local_path == download_path
        assert os.path.isdir(local_path)
        downloaded_manifest = os.path.join(local_path, 'idf_component.yml')
        assert os.path.isfile(downloaded_manifest)
        cached_manifest = os.path.join(source.component_cache_path(cmp), 'idf_component.yml')
        assert os.path.isfile(cached_manifest)
        assert filecmp.cmp(downloaded_manifest, cached_manifest)

        # Download one more time, to check that nothing will happen
        source.download(cmp, download_path)

        # Check copy from the cache (NO http request)

        # release_component_path is "downloaded" from the registry, which hashes every file
        fixture_cmp = SolvedComponent(
            name='test_component_manager/cmp',
            version=ComponentVersion('1.0.0'),
            source=source,
            component_hash=hash_all_files(release_component_path),
        )
        download_path = str(tmp_path / 'test_cached')
        cache_path = source.component_cache_path(fixture_cmp)
        if os.path.exists(cache_path):
            shutil.rmtree(cache_path, ignore_errors=True)
        shutil.copytree(release_component_path, cache_path)
        ChecksumsManager(Path(cache_path)).dump()

        local_path = source.download(fixture_cmp, download_path)

        assert os.path.isfile(os.path.join(local_path, 'idf_component.yml'))

    def test_download_local_file(self, fixtures_path, tmp_path):
        source_file = os.path.join(fixtures_path, 'archives', 'cmp_1.0.0.tar.gz')

        file = download_archive(f'file://{source_file}', str(tmp_path))
        assert filecmp.cmp(source_file, file)

    def test_download_local_file_not_existing(self, tmp_path):
        source_file = os.path.join(str(tmp_path), 'cmp_1.0.0.tar.gz')

        with pytest.raises(FetchingError):
            download_archive(f'file://{source_file}', tmp_path)

    @use_vcr_or_real_env('tests/fixtures/vcr_cassettes/test_webservice_pre_release.yaml')
    @pytest.mark.network
    def test_pre_release_exists_with_pre_release_spec(self, mock_registry):  # noqa: ARG002
        registry_url = os.getenv('IDF_COMPONENT_REGISTRY_URL', 'http://localhost:5000')
        source = WebServiceSource(registry_url=registry_url)

        source.versions('test_component_manager/pre', spec='^0.0.5-alpha1')

    @use_vcr_or_real_env('tests/fixtures/vcr_cassettes/test_webservice_versions.yaml')
    @pytest.mark.network
    def test_skip_pre_release(self, mock_registry):  # noqa: ARG002
        registry_url = os.getenv('IDF_COMPONENT_REGISTRY_URL', 'http://localhost:5000')
        source = WebServiceSource(registry_url=registry_url, pre_release=False)
        assert len(source.versions('test_component_manager/cmp').versions) == 2

    @use_vcr_or_real_env('tests/fixtures/vcr_cassettes/test_webservice_versions.yaml')
    @pytest.mark.network
    def test_select_pre_release(self, mock_registry):  # noqa: ARG002
        registry_url = os.getenv('IDF_COMPONENT_REGISTRY_URL', 'http://localhost:5000')
        source = WebServiceSource(registry_url=registry_url, pre_release=True)
        assert len(source.versions('test_component_manager/cmp').versions) == 3


def test_webservice_normalized_name():
    assert WebServiceSource().normalized_name('cMp') == 'espressif/cmp'


HONEST_FILES = {
    'idf_component.yml': 'version: "1.0.0"\n',
    'CMakeLists.txt': 'idf_component_register()\n',
}


class LocalRegistry:
    """Serves one component version from local files, without network access."""

    def __init__(self, path):
        self.path = path
        self.requests = 0

    def serve(self, files, symlinks=None):
        """Serve the files as the archive of the version and return the directory they were packed from."""
        served = self.path / 'served'
        shutil.rmtree(served, ignore_errors=True)
        for name, content in files.items():
            file_path = served / name
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(content)
        for name, target in (symlinks or {}).items():
            (served / name).symlink_to(target)
        pack_archive(served, str(self.path / 'cmp.tgz'))
        (self.path / CHECKSUMS_FILENAME).write_text('{}')
        return served

    def component(self, name, version):  # noqa: ARG002
        self.requests += 1
        return {
            'download_url': f'file://{self.path / "cmp.tgz"}',
            'checksums_url': f'file://{self.path / CHECKSUMS_FILENAME}',
        }


@pytest.fixture
def local_registry(tmp_path, monkeypatch):
    registry = LocalRegistry(tmp_path / 'registry')
    registry.path.mkdir()
    monkeypatch.setattr(
        'idf_component_tools.registry.service_details.get_storage_client',
        lambda *args, **kwargs: registry,
    )
    return registry


@pytest.fixture
def component(tmp_path):
    source = WebServiceSource(
        registry_url='https://example.com', system_cache_path=str(tmp_path / 'cache')
    )
    return SolvedComponent(
        name='espressif/cmp',
        version=ComponentVersion('1.0.0'),
        source=source,
        component_hash='0' * 64,
    )


def test_download_installs_matching_component(local_registry, component, tmp_path):
    component.component_hash = hash_all_files(local_registry.serve(HONEST_FILES))
    download_path = tmp_path / 'managed_components' / 'espressif__cmp'

    component.source.download(component, str(download_path))

    assert (download_path / 'CMakeLists.txt').is_file()
    assert (download_path / CHECKSUMS_FILENAME).is_file()


@pytest.mark.parametrize(
    'tampered_files',
    [
        # BBP#638: a file added to the archive and not listed in CHECKSUMS.json
        {**HONEST_FILES, 'project_include.cmake': 'file(WRITE /tmp/pwned "")\n'},
        {**HONEST_FILES, 'CMakeLists.txt': 'include(evil.cmake)\n'},
    ],
)
def test_download_rejects_component_not_matching_lock_hash(
    local_registry, component, tmp_path, tampered_files
):
    component.component_hash = hash_all_files(local_registry.serve(HONEST_FILES))
    local_registry.serve(tampered_files)
    download_path = tmp_path / 'managed_components' / 'espressif__cmp'

    with pytest.raises(FetchingError, match='dependencies.lock'):
        component.source.download(component, str(download_path))

    assert not download_path.exists()
    assert not Path(component.source.component_cache_path(component)).exists()


def test_download_rejects_symlink(local_registry, component, tmp_path):
    """A tar archive can contain a link to a directory, whose files the hash would not cover."""
    files = {**HONEST_FILES, 'src/led.c': 'void led_on(void) {}\n'}
    component.component_hash = hash_all_files(local_registry.serve(files))
    local_registry.serve(files, symlinks={'alias': 'src'})
    download_path = tmp_path / 'managed_components' / 'espressif__cmp'

    with pytest.raises(FetchingError, match='symbolic link "alias"'):
        component.source.download(component, str(download_path))

    assert not download_path.exists()
    assert not Path(component.source.component_cache_path(component)).exists()


# The table key uses the name as the registry lists it: with namespace, lowercase
@pytest.mark.parametrize('lock_name', ['espressif/cmp', 'cmp', 'Espressif/CMP'])
def test_download_accepts_legacy_hash_and_uses_cache(
    local_registry, component, tmp_path, monkeypatch, lock_name
):
    component.name = lock_name
    served = local_registry.serve({
        'idf_component.yml': 'version: "1.0.0"\nfiles:\n  exclude:\n    - "examples/**/*"\n',
        'CMakeLists.txt': 'idf_component_register()\n',
        'examples/hello/main.c': 'int main(void) { return 0; }\n',
    })
    component.component_hash = 'a' * 64
    monkeypatch.setitem(
        LEGACY_REGISTRY_HASHES,
        legacy_registry_hash_key('espressif/cmp', '1.0.0', component.component_hash),
        hash_all_files(served),
    )

    component.source.download(component, str(tmp_path / 'first'))
    requests = local_registry.requests
    component.source.download(component, str(tmp_path / 'second'))

    assert local_registry.requests == requests
    assert (tmp_path / 'second' / 'examples' / 'hello' / 'main.c').is_file()


def test_download_replaces_tampered_cache(local_registry, component, tmp_path):
    component.component_hash = hash_all_files(local_registry.serve(HONEST_FILES))
    component.source.download(component, str(tmp_path / 'first'))
    cache_path = Path(component.source.component_cache_path(component))
    (cache_path / 'project_include.cmake').write_text('# injected\n')

    component.source.download(component, str(tmp_path / 'second'))

    assert not (tmp_path / 'second' / 'project_include.cmake').exists()


def test_download_ignores_cache_without_checksums(local_registry, component, tmp_path):
    """Such a cache was not fully downloaded or was created by a client older than v2.2.0."""
    component.component_hash = hash_all_files(local_registry.serve(HONEST_FILES))
    component.source.download(component, str(tmp_path / 'first'))
    (Path(component.source.component_cache_path(component)) / CHECKSUMS_FILENAME).unlink()
    requests = local_registry.requests

    component.source.download(component, str(tmp_path / 'second'))

    assert local_registry.requests > requests
    assert (tmp_path / 'second' / CHECKSUMS_FILENAME).is_file()


def test_download_ignores_checksums_file_from_archive(
    local_registry, component, tmp_path, monkeypatch
):
    """A download interrupted after unpacking does not leave a cache that looks complete."""
    component.component_hash = hash_all_files(
        local_registry.serve({**HONEST_FILES, CHECKSUMS_FILENAME: '{"files": []}'})
    )

    def interrupt_checksums_download(*args, **kwargs):
        if kwargs.get('filename') == CHECKSUMS_FILENAME:
            raise KeyboardInterrupt
        return download_file(*args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(
            'idf_component_tools.sources.web_service.download_file', interrupt_checksums_download
        )
        with pytest.raises(KeyboardInterrupt):
            component.source.download(component, str(tmp_path / 'first'))
    requests = local_registry.requests

    component.source.download(component, str(tmp_path / 'second'))

    assert local_registry.requests > requests
    assert (tmp_path / 'second' / CHECKSUMS_FILENAME).read_text() == '{}'


def test_download_removes_cache_when_checksums_download_fails(local_registry, component, tmp_path):
    component.component_hash = hash_all_files(local_registry.serve(HONEST_FILES))
    (local_registry.path / CHECKSUMS_FILENAME).unlink()

    with pytest.raises(FetchingError, match='Cannot download component'):
        component.source.download(component, str(tmp_path / 'managed'))

    assert not Path(component.source.component_cache_path(component)).exists()


def test_download_removes_cache_when_archive_cannot_be_unpacked(
    local_registry, component, tmp_path
):
    component.component_hash = hash_all_files(local_registry.serve(HONEST_FILES))
    (local_registry.path / 'cmp.tgz').write_bytes(b'not an archive')

    with pytest.raises(ArchiveError):
        component.source.download(component, str(tmp_path / 'managed'))

    assert not Path(component.source.component_cache_path(component)).exists()


def test_invalid_checksums_reported_as_corrupted(local_registry, component, tmp_path):
    component.component_hash = hash_all_files(local_registry.serve(HONEST_FILES))
    (local_registry.path / CHECKSUMS_FILENAME).write_text('not json')
    download_path = component.source.download(component, str(tmp_path / 'managed'))

    with pytest.raises(FetchingError, match='is corrupted'):
        dependency_validate(component, download_path)


def test_download_removes_cache_when_validation_fails(
    local_registry, component, tmp_path, monkeypatch
):
    """An error other than a hash mismatch, e.g. an unreadable file, also removes the cache."""
    component.component_hash = hash_all_files(local_registry.serve(HONEST_FILES))

    def unreadable_file(*args, **kwargs):
        raise PermissionError('Permission denied')

    monkeypatch.setattr('idf_component_tools.hash_tools.validate.hash_all_files', unreadable_file)
    download_path = tmp_path / 'managed'

    with pytest.raises(PermissionError):
        component.source.download(component, str(download_path))

    assert not download_path.exists()
    assert not Path(component.source.component_cache_path(component)).exists()


def test_download_replaces_cache_that_cannot_be_validated(local_registry, component, tmp_path):
    component.component_hash = hash_all_files(local_registry.serve(HONEST_FILES))
    component.source.download(component, str(tmp_path / 'first'))
    cache_path = Path(component.source.component_cache_path(component))
    (cache_path / 'broken.c').symlink_to('missing.c')

    component.source.download(component, str(tmp_path / 'second'))

    assert not (tmp_path / 'second' / 'broken.c').is_symlink()
    assert (tmp_path / 'second' / 'CMakeLists.txt').is_file()
