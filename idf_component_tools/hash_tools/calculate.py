# SPDX-FileCopyrightText: 2022-2026 Espressif Systems (Shanghai) CO LTD
# SPDX-License-Identifier: Apache-2.0
"""Tools for hashing and hash validation for whole packages"""

import json
import os
import typing as t
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlparse

from idf_component_tools.errors import ProcessingError
from idf_component_tools.file_tools import filtered_paths

from .constants import BLOCK_SIZE, CHECKSUMS_FILENAME
from .errors import HashNotEqualError


def hash_object(obj: t.Any) -> str:
    """Calculate sha256 of passed json-serialisable object"""
    sha = sha256()
    json_string = json.dumps(obj, sort_keys=True, separators=(',', ':'))
    sha.update(json_string.encode())
    return sha.hexdigest()


def hash_file(file_path: t.Union[str, Path]) -> str:
    """Calculate sha256 of file"""
    sha = sha256()

    try:
        with open(Path(file_path).as_posix(), 'rb') as f:
            while True:
                block = f.read(BLOCK_SIZE)
                if not block:
                    break
                sha.update(block)
    except FileNotFoundError:
        raise ProcessingError(f'Path {file_path} does not exist or is a broken symbolic link')

    return sha.hexdigest()


def hash_url(url_string: str) -> str:
    url = urlparse(url_string)
    netloc = url.netloc
    path = '/'.join(filter(None, url.path.split('/')))
    normalized_path = '/'.join([netloc, path])
    return sha256(normalized_path.encode('utf-8')).hexdigest()


def hash_dir(
    root: t.Union[str, Path],
    use_gitignore: bool = False,
    include: t.Optional[t.Iterable[str]] = None,
    exclude: t.Optional[t.Iterable[str]] = None,
    exclude_default: bool = True,
) -> str:
    """Calculate sha256 of sha256 of all files and file names."""
    sha = sha256()

    paths = sorted(
        filtered_paths(
            root,
            use_gitignore=use_gitignore,
            include=include,
            exclude=exclude,
            exclude_default=exclude_default,
        ),
        key=lambda path: path.relative_to(root).as_posix(),
    )
    for file_path in paths:
        if file_path.is_dir():
            continue

        # Add file path
        sha.update(file_path.relative_to(root).as_posix().encode('utf-8'))

        # Add content hash
        sha.update(hash_file(file_path).encode('utf-8'))

    return sha.hexdigest()


def check_no_symlinks(root: t.Union[str, Path]) -> None:
    """Reject symbolic links in a component.

    ``hash_dir`` skips links to directories, so the files they point to would be installed
    without being hashed.

    :param root: Path to the component
    :raises HashNotEqualError: The component contains a symbolic link
    """
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            path = Path(dirpath, name)
            if path.is_symlink():
                raise HashNotEqualError(
                    f'Component in "{root}" contains a symbolic link '
                    f'"{path.relative_to(root).as_posix()}", which is not allowed'
                )


def hash_all_files(root: t.Union[str, Path]) -> str:
    """Calculate the component hash of every file of a component.

    :param root: Path to the component
    :return: SHA-256 hex digest of the component's files
    :raises HashNotEqualError: The component contains a symbolic link
    """
    check_no_symlinks(root)
    return hash_dir(root, exclude={CHECKSUMS_FILENAME}, exclude_default=False)
