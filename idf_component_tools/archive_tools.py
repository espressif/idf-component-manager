# SPDX-FileCopyrightText: 2022-2026 Espressif Systems (Shanghai) CO LTD
# SPDX-License-Identifier: Apache-2.0
"""Set of tools to work with archives"""

import os
import platform
import re
import tarfile
import typing as t
from functools import lru_cache
from pathlib import Path
from shutil import get_archive_formats

from .errors import FatalError
from .file_tools import prepare_empty_directory
from .messages import warn


class ArchiveError(FatalError):
    pass


# Extraction filters (PEP 706) were also backported to security releases (3.8.17, 3.9.17,
# 3.10.12, 3.11.4), so check for the feature instead of the Python version, as recommended in
# https://docs.python.org/3/library/tarfile.html#supporting-older-python-versions
HAS_TAR_EXTRACTION_FILTER = hasattr(tarfile, 'data_filter')

# Known bypasses of the extraction filters (https://github.com/python/cpython/issues/135034,
# CVE-2025-4517 and others) were fixed in 3.9.23, 3.10.18, 3.11.13, 3.12.11 and 3.13.4.
# The fix added os.path.ALLOW_MISSING, so check for it. It is also missing without filters.
HAS_PATCHED_TAR_EXTRACTION_FILTER = hasattr(os.path, 'ALLOW_MISSING')


KNOWN_MIME_TYPES = [
    'application/x-tar',
    'application/x-gtar',
    'application/zip',
    'application/gzip',
    'application/tar+gzip',
    'application/octet-stream',
]

KNOWN_ARCHIVE_EXTENSIONS = [
    'tar.bz2',
    'tar.gz',
    'tar.xz',
    'tar',
    'tbz2',
    'tgz',
    'txz',
    'zip',
]


def get_archive_extension(filename: str) -> t.Optional[str]:
    """Get archive extension from filename.

    :param filename: archive filename
    :return: extension or None
    """
    try:
        return f'.{get_format_from_path(filename)[1]}'
    except ArchiveError:
        return None


def get_format_from_path(path):
    """Returns tuple of format , extension, unpacking function or None"""

    if re.search(r'(\.tar\.gz$)|(\.tgz$)', path):
        return ('gztar', 'tgz', unpack_tar)
    elif path.endswith('.zip'):
        return ('zip', 'zip', unpack_zip)
    elif re.search(r'(\.tar\.bz2$)|(\.tbz2$)', path):
        return ('bztar', 'tbz2', unpack_tar)
    elif re.search(r'(\.tar\.xz$)|(\.txz$)', path):
        return ('xztar', 'txz', unpack_tar)
    elif path.endswith('.tar'):
        return ('tar', 'tar', unpack_tar)
    else:
        raise ArchiveError(f'Unknown archive extension for path: {path}')


def is_known_format(fmt):
    for known_format in get_archive_formats():
        if fmt == known_format[0]:
            return True

    return False


@lru_cache(maxsize=None)
def _warn_unpatched_tar_extraction_filter() -> None:
    """Warn once per run instead of for every extracted archive."""
    warn(
        f'Python {platform.python_version()} cannot reliably prevent tar archives from '
        'writing files outside the destination directory, because its tar extraction filter '
        '(PEP 706) is missing or has known bypasses. Please update to Python 3.9.23, 3.10.18, '
        '3.11.13, 3.12.11, 3.13.4 or newer. Python 3.7 and 3.8 have no fixed release.'
    )


def safe_extractall(tar: tarfile.TarFile, destination_directory: t.Union[str, Path]) -> None:
    """Extract all members of ``tar`` without writing outside ``destination_directory``.

    Uses the ``data`` extraction filter (PEP 706), which rejects absolute and ``..`` paths,
    links pointing outside the destination and special files. On Python versions without
    the filter or with known bypasses of it, a warning is shown. Without the filter, the
    archive is extracted without these checks.

    :raises ArchiveError: if the filter rejects a member
    """
    # Remove when all supported Python versions have the patched filter
    if not HAS_PATCHED_TAR_EXTRACTION_FILTER:
        _warn_unpatched_tar_extraction_filter()

    if not HAS_TAR_EXTRACTION_FILTER:
        tar.extractall(destination_directory)  # noqa: S202
        return

    try:
        tar.extractall(destination_directory, filter='data')
    except tarfile.FilterError as e:
        raise ArchiveError(str(e)) from e


def unpack_tar(file, destination_directory):
    """Unpack .(tar.|t)(xz|gz|bz2) file"""
    try:
        tar = tarfile.open(file)
        prepare_empty_directory(destination_directory)
    except tarfile.TarError:
        raise ArchiveError(f'{file} is not a valid tar archive')

    try:
        safe_extractall(tar, destination_directory)
    except ArchiveError as e:
        raise ArchiveError(f'Cannot extract archive "{file}": {e}') from e
    finally:
        tar.close()


def unpack_zip(file, destination_directory):
    """Unpack zip file"""
    import zipfile

    if not zipfile.is_zipfile(file):
        raise ArchiveError(f'{file} is not a zip file')

    prepare_empty_directory(destination_directory)

    with zipfile.ZipFile(file) as archive:
        for item in archive.infolist():
            archive.extract(item, destination_directory)


def unpack_archive(file: t.Union[str, Path], destination_directory: str) -> None:
    prepare_empty_directory(destination_directory)
    archive_format, ext, handler = get_format_from_path(file)
    if not is_known_format(archive_format):
        raise ArchiveError(f'.{ext} files are not supported on your system')
    handler(file, destination_directory)


def pack_archive(source_dir: t.Union[str, Path], archive_filepath: str) -> None:
    """Create tar+gzip archive"""
    try:
        with tarfile.open(archive_filepath, 'w:gz') as archive:
            archive.add(source_dir, arcname='./')
    except tarfile.TarError:
        raise ArchiveError(f'{archive_filepath} is not a valid tar archive')
