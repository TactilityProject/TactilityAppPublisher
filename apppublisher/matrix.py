# License: Apache License v2
"""Discovers the app folders of a project and emits a GitHub Actions matrix.

Every platform has one job, which builds all apps of that platform one after another: the checkout, the
ESP-IDF container and the SDK download happen once per platform, and the compiler cache fills up as the apps
build. An ESP32 platform builds in the ESP-IDF container, a simulator platform (linux-x86_64, macos-arm64, ...)
on a runner of that operating system. An app built on another operating system would get a binary of the
wrong format."""

import json
import os
import urllib.request
from pathlib import Path

from .manifest import read_properties_file

MANIFEST = "manifest.properties"
CDN_URL = os.environ.get("TT_CDN", "https://cdn.tactilityproject.org")

ESP_RUNNER = "ubuntu-latest"

# The runner of each simulator platform, like the SDK jobs of the firmware. linux-aarch64 is cross-compiled
# by tt in a container, which needs QEMU (see the build-platform action).
SIMULATOR_RUNNERS = {
    "linux-x86_64": "ubuntu-24.04",
    "linux-aarch64": "ubuntu-24.04",
    "macos-arm64": "macos-latest",
    "macos-x86_64": "macos-15-intel",
}


def is_simulator_platform(platform):
    return platform.startswith(("linux-", "macos-"))


def get_app_names(apps_dir):
    names = []
    for entry in sorted(os.listdir(apps_dir)):
        app_dir = Path(apps_dir) / entry
        if app_dir.is_dir() and (app_dir / MANIFEST).is_file():
            names.append(entry)
    return names


def load_sdk_platforms(sdk_version):
    """The platforms of an SDK version, from its index on the CDN"""
    # The CDN refuses the default User-Agent of urllib
    request = urllib.request.Request(f"{CDN_URL}/sdk/{sdk_version}/index.json", headers={"User-Agent": "apppublisher"})
    with urllib.request.urlopen(request, timeout=30) as response:
        index = json.load(response)
    return sorted(index.get("platforms", {}))


def get_platforms(manifest, sdk_platforms, sdk_version=None):
    """The platforms of an app. "all" means every platform of its SDK.
    @param sdk_platforms a function that returns the platforms of an SDK version
    @param sdk_version the SDK version of a manifest without target.sdk, which tt resolves from tactility.properties"""
    platforms = [platform.strip() for platform in manifest.get("target.platforms", "").split(",") if platform.strip()]
    if platforms == ["all"]:
        version = manifest.get("target.sdk") or sdk_version
        if not version:
            raise ValueError(f"No SDK version for {manifest.get('id', '?')}: it has no target.sdk and none was given")
        return sdk_platforms(version)
    return platforms


def get_runner(platform):
    if not is_simulator_platform(platform):
        return ESP_RUNNER
    if platform not in SIMULATOR_RUNNERS:
        raise ValueError(f"No runner for platform {platform}")
    return SIMULATOR_RUNNERS[platform]


def get_jobs(app_platforms):
    """The build jobs: one per platform, with the apps of that platform, comma separated
    @param app_platforms a dict of app name to its platforms"""
    apps_per_platform = {}
    for app_name, platforms in app_platforms.items():
        for platform in platforms:
            apps_per_platform.setdefault(platform, []).append(app_name)
    return [{"platform": platform, "runner": get_runner(platform), "apps": ",".join(apps)}
            for platform, apps in sorted(apps_per_platform.items())]


def get_matrix(apps_dir, sdk_platforms=None, sdk_version=None):
    if sdk_platforms is None:
        cache = {}
        def sdk_platforms(version):
            if version not in cache:
                cache[version] = load_sdk_platforms(version)
            return cache[version]
    app_platforms = {}
    for app_name in get_app_names(apps_dir):
        manifest = read_properties_file(os.path.join(apps_dir, app_name, MANIFEST))
        app_platforms[app_name] = get_platforms(manifest, sdk_platforms, sdk_version)
    return {"include": get_jobs(app_platforms)}


def matrix(apps_dir, sdk_version=None):
    """Prints the matrix, or writes it to the GITHUB_OUTPUT file when that is set"""
    matrix_json = json.dumps(get_matrix(apps_dir, sdk_version=sdk_version))
    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a") as file:
            file.write(f"matrix={matrix_json}\n")
    else:
        print(matrix_json)
