# License: Apache License v2
"""Merges the packages of an app that were built per platform into one package.

Each build job packages the platforms it built (bin/<platform>/...). The other files of the packages
(manifest, assets, icons) come from the same sources, so they must be the same."""

import io
import os
import shutil
import sys
import tarfile
from pathlib import Path


def read_members(path):
    """@return a dict of member name to (TarInfo, data or None for directories)"""
    members = {}
    with tarfile.open(path, mode="r") as tar:
        for info in tar.getmembers():
            if not (info.isfile() or info.isdir()):
                raise ValueError(f"{path}: {info.name} is not a file or folder")
            data = tar.extractfile(info).read() if info.isfile() else None
            members[info.name] = (info, data)
    return members


def merge_packages(paths, output_path):
    """Merge packages into one. Exits when they have a different file at the same path."""
    merged = {}
    for path in paths:
        for name, (info, data) in read_members(path).items():
            if name in merged:
                existing_info, existing_data = merged[name]
                if existing_info.isdir() != info.isdir() or existing_data != data:
                    print(f"ERROR: {name} differs between the packages of {os.path.basename(output_path)}: {paths}")
                    sys.exit(1)
                continue
            merged[name] = (info, data)
    # Sorted, so a folder comes before its contents, like in the packages of tt
    with tarfile.open(output_path, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name in sorted(merged):
            info, data = merged[name]
            tar.addfile(info, io.BytesIO(data) if data is not None else None)


def merge(source_directory, output_directory):
    """Merge the .app files in the folders of source_directory by file name, into output_directory"""
    packages = {}
    for path in sorted(Path(source_directory).rglob("*.app")):
        packages.setdefault(path.name, []).append(str(path))
    os.makedirs(output_directory, exist_ok=True)
    for name, paths in sorted(packages.items()):
        output_path = os.path.join(output_directory, name)
        if len(paths) == 1:
            shutil.copyfile(paths[0], output_path)
        else:
            print(f"Merging {len(paths)} packages into {name}")
            merge_packages(paths, output_path)
