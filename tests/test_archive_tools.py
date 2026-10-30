# SPDX-FileCopyrightText: 2022-2026 Espressif Systems (Shanghai) CO LTD
# SPDX-License-Identifier: Apache-2.0

import io
import os
import shutil
import sys
import tarfile
import tempfile
from filecmp import dircmp

import pytest

from idf_component_tools.archive_tools import (
    HAS_TAR_EXTRACTION_FILTER,
    ArchiveError,
    _warn_unpatched_tar_extraction_filter,
    get_format_from_path,
    is_known_format,
    pack_archive,
    unpack_archive,
    unpack_tar,
    unpack_zip,
)


@pytest.fixture
def archive_path(fixtures_path):
    def inner(ext):
        return os.path.join(
            fixtures_path,
            'archives',
            f'cmp_1.0.0.{ext}',
        )

    return inner


class TestUtilsArchive:
    def test_get_format_from_path(self):
        with pytest.raises(ArchiveError):
            get_format_from_path('sdf')
        assert get_format_from_path('sdf.tar') == ('tar', 'tar', unpack_tar)
        assert get_format_from_path('sdf.tgz') == ('gztar', 'tgz', unpack_tar)
        assert get_format_from_path('sdf.tar.gz') == ('gztar', 'tgz', unpack_tar)
        assert get_format_from_path('sdf.zip') == ('zip', 'zip', unpack_zip)

    def test_is_known_format(self):
        assert not is_known_format('sdf')
        assert is_known_format('tar')
        assert is_known_format('zip')
        assert is_known_format('gztar')

    @pytest.mark.parametrize(
        ['ext', 'func'],
        [
            ('tar.gz', unpack_tar),
            ('zip', unpack_zip),
        ],
    )
    def test_unpack_archive_tgz(self, ext, func, archive_path, tmp_path):
        target = tmp_path / 'cmp'

        func(archive_path(ext), str(target))

        assert (target / 'CMakeLists.txt').is_file()
        assert (target / 'include').is_dir()
        assert (target / 'include' / 'cmp.h').is_file()

    def test_unpack_archive(self, archive_path):
        tempdir = tempfile.mkdtemp()
        target1 = os.path.join(tempdir, 'cmp_1')
        target2 = os.path.join(tempdir, 'cmp_2')

        try:
            unpack_archive(archive_path('zip'), target1)
            unpack_archive(archive_path('tar.gz'), target2)

            assert os.path.isfile(os.path.join(target1, 'CMakeLists.txt'))
            assert os.path.isfile(os.path.join(target2, 'CMakeLists.txt'))
            assert dircmp(target1, target2)

        finally:
            shutil.rmtree(tempdir)

    def test_pack_archive_creates_valid_relative_tar(self, tmp_path):
        source_dir = tmp_path / 'test_component'
        source_dir.mkdir()
        (source_dir / 'file.txt').touch()
        archive_file = tmp_path / 'archive'
        pack_archive(source_dir, archive_file)

        assert archive_file.exists()

        with tarfile.open(archive_file, 'r:gz') as tar:
            names = tar.getnames()

        # Verify: no absolute paths, files stored at top-level (relative './')
        assert all(not n.startswith('/') for n in names)
        assert './file.txt' in names


SENTINEL_PAYLOAD = 'tar-slip-sentinel'

requires_extraction_filter = pytest.mark.skipif(
    not HAS_TAR_EXTRACTION_FILTER,
    reason='Python without tar extraction filters (PEP 706)',
)


class TestTarExtractionSafety:
    """Archives downloaded from a registry must never write outside the destination.

    Covers the classic tar extraction path traversal (CWE-22, CVE-2007-4559):
    ``../`` members, absolute member paths, and symlinks pointing outside the
    destination directory.
    """

    @staticmethod
    def _make_archive(path, members):
        with tarfile.open(path, 'w:gz') as tar:
            for name, kind, payload in members:
                info = tarfile.TarInfo(name)
                if kind == 'file':
                    data = payload.encode()
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
                elif kind == 'symlink':
                    info.type = tarfile.SYMTYPE
                    info.linkname = payload
                    tar.addfile(info)

    def _destination(self, tmp_path):
        destination = tmp_path / 'components' / 'cmp'
        destination.mkdir(parents=True)
        return destination

    @requires_extraction_filter
    def test_rejects_parent_directory_member(self, tmp_path):
        archive = tmp_path / 'evil.tar.gz'
        self._make_archive(archive, [('../escape.txt', 'file', SENTINEL_PAYLOAD)])

        with pytest.raises(ArchiveError, match='Cannot extract archive'):
            unpack_archive(str(archive), str(self._destination(tmp_path)))

        assert not (tmp_path / 'escape.txt').exists()

    @requires_extraction_filter
    def test_absolute_path_member_cannot_escape(self, tmp_path):
        archive = tmp_path / 'evil.tar.gz'
        escape = tmp_path / 'absolute_escape.txt'
        self._make_archive(archive, [(str(escape), 'file', SENTINEL_PAYLOAD)])

        destination = self._destination(tmp_path)
        if sys.platform == 'win32':
            # 'C:\...' is still absolute after the filter strips leading separators
            with pytest.raises(ArchiveError, match='Cannot extract archive'):
                unpack_archive(str(archive), str(destination))
        else:
            unpack_archive(str(archive), str(destination))
            # The filter strips the leading '/' and extracts the member inside the destination
            assert (destination / str(escape).lstrip('/')).read_text() == SENTINEL_PAYLOAD

        assert not escape.exists()

    @requires_extraction_filter
    def test_rejects_symlink_pointing_outside(self, tmp_path):
        archive = tmp_path / 'evil.tar.gz'
        self._make_archive(
            archive,
            [
                ('link', 'symlink', str(tmp_path / 'outside')),
                ('link/escape.txt', 'file', SENTINEL_PAYLOAD),
            ],
        )

        with pytest.raises(ArchiveError, match='Cannot extract archive'):
            unpack_archive(str(archive), str(self._destination(tmp_path)))

        assert not (tmp_path / 'outside').exists()

    def test_extracts_benign_archive(self, tmp_path):
        archive = tmp_path / 'good.tar.gz'
        self._make_archive(
            archive,
            [
                ('./CMakeLists.txt', 'file', 'idf_component_register(SRCS "main.c")'),
                ('./include/cmp.h', 'file', '#pragma once'),
            ],
        )

        destination = self._destination(tmp_path)
        unpack_archive(str(archive), str(destination))

        assert (destination / 'CMakeLists.txt').is_file()
        assert (destination / 'include' / 'cmp.h').is_file()

    @pytest.fixture
    def warn(self, mocker):
        _warn_unpatched_tar_extraction_filter.cache_clear()
        yield mocker.patch('idf_component_tools.archive_tools.warn')
        _warn_unpatched_tar_extraction_filter.cache_clear()

    @pytest.mark.filterwarnings('ignore::DeprecationWarning')
    def test_warns_once_without_extraction_filter(self, tmp_path, monkeypatch, warn):
        monkeypatch.setattr('idf_component_tools.archive_tools.HAS_TAR_EXTRACTION_FILTER', False)
        monkeypatch.setattr(
            'idf_component_tools.archive_tools.HAS_PATCHED_TAR_EXTRACTION_FILTER', False
        )
        archive = tmp_path / 'good.tar.gz'
        self._make_archive(archive, [('./CMakeLists.txt', 'file', 'idf_component_register()')])

        destination = self._destination(tmp_path)
        unpack_archive(str(archive), str(destination))
        unpack_archive(str(archive), str(tmp_path / 'second'))

        warn.assert_called_once()
        assert 'PEP 706' in warn.call_args[0][0]
        assert (destination / 'CMakeLists.txt').is_file()

    @requires_extraction_filter
    def test_warns_and_uses_unpatched_extraction_filter(self, tmp_path, monkeypatch, warn):
        monkeypatch.setattr(
            'idf_component_tools.archive_tools.HAS_PATCHED_TAR_EXTRACTION_FILTER', False
        )
        archive = tmp_path / 'evil.tar.gz'
        self._make_archive(archive, [('../escape.txt', 'file', SENTINEL_PAYLOAD)])

        with pytest.raises(ArchiveError, match='Cannot extract archive'):
            unpack_archive(str(archive), str(self._destination(tmp_path)))

        warn.assert_called_once()
        assert not (tmp_path / 'escape.txt').exists()

    @requires_extraction_filter
    def test_does_not_warn_with_patched_extraction_filter(self, tmp_path, monkeypatch, warn):
        monkeypatch.setattr(
            'idf_component_tools.archive_tools.HAS_PATCHED_TAR_EXTRACTION_FILTER', True
        )
        archive = tmp_path / 'good.tar.gz'
        self._make_archive(archive, [('./CMakeLists.txt', 'file', 'idf_component_register()')])

        unpack_archive(str(archive), str(self._destination(tmp_path)))

        warn.assert_not_called()
