# SPDX-FileCopyrightText: 2022-2026 Espressif Systems (Shanghai) CO LTD
# SPDX-License-Identifier: Apache-2.0

import io
import os
import shutil
import tarfile
import tempfile
from filecmp import dircmp

import pytest

from idf_component_tools.archive_tools import (
    ArchiveError,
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

    def test_rejects_parent_directory_member(self, tmp_path):
        archive = tmp_path / 'evil.tar.gz'
        self._make_archive(archive, [('../escape.txt', 'file', SENTINEL_PAYLOAD)])

        with pytest.raises(ArchiveError, match='Cannot extract archive'):
            unpack_archive(str(archive), str(self._destination(tmp_path)))

        assert not (tmp_path / 'escape.txt').exists()

    def test_absolute_path_member_cannot_escape(self, tmp_path):
        archive = tmp_path / 'evil.tar.gz'
        escape = tmp_path / 'absolute_escape.txt'
        self._make_archive(archive, [(str(escape), 'file', SENTINEL_PAYLOAD)])

        destination = self._destination(tmp_path)
        try:
            unpack_archive(str(archive), str(destination))
        except ArchiveError:
            # Rejected outright is fine as well.
            pass

        # Either rejected, or the leading slash is stripped and the member is
        # extracted inside the destination. Nothing may land at the absolute path.
        assert not escape.exists()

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
