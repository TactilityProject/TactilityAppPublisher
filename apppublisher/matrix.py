# License: Apache License v2
"""Discovers the app folders of a project and emits a GitHub Actions matrix.

Every platform of an app is built in its own job, so they run in parallel: an ESP32 platform in the
ESP-IDF container, a simulator platform (linux-x86_64, macos-arm64, ...) on a runner of that operating
system. An app built on another operating system would get a binary of the wrong format."""

import json
import os
import urllib.request
from pathlib import Path

from .manifest import read_properties_file

MANIFEST = "manifest.properties"
CDN_URL = os.environ.get("TT_CDN", "https://cdn.tactilityproject.org")

ESP_RUNNER = "ubuntu-latest"
# The most jobs that GitHub Actions allows in one matrix
MATRIX_MAX_JOBS = 256

# The runner of each simulator platform, like the SDK jobs of the firmware. linux-aarch64 is cross-compiled
# by tt in a container, which needs QEMU (see the build-app action).
SIMULATOR_RUNNERS = {
    "linux-x86_64": "ubuntu-24.04",
    "linux-aarch64": "ubuntu-24.04",
    "macos-arm64": "macos-latest",
    "macos-x86_64": "macos-15-intel",
}


# Simulator platforms that tt cross-compiles in a container. The warm cache job builds its image once, for the other jobs.
CONTAINER_PLATFORMS = ("linux-aarch64",)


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


def get_platforms(manifest, sdk_platforms):
    """The platforms of an app. "all" means every platform of its SDK.
    @param sdk_platforms a function that returns the platforms of an SDK version"""
    platforms = [platform.strip() for platform in manifest.get("target.platforms", "").split(",") if platform.strip()]
    if platforms == ["all"]:
        return sdk_platforms(manifest["target.sdk"])
    return platforms


def get_runner(app_name, platform):
    if not is_simulator_platform(platform):
        return ESP_RUNNER
    if platform not in SIMULATOR_RUNNERS:
        raise ValueError(f"{app_name}: no runner for platform {platform}")
    return SIMULATOR_RUNNERS[platform]


def get_jobs(app_name, platforms):
    """The build jobs of an app: one per platform"""
    return [{"app_name": app_name, "platform": platform, "runner": get_runner(app_name, platform)} for platform in platforms]


def get_matrix(apps_dir, sdk_platforms=None):
    if sdk_platforms is None:
        cache = {}
        def sdk_platforms(version):
            if version not in cache:
                cache[version] = load_sdk_platforms(version)
            return cache[version]
    jobs = []
    for app_name in get_app_names(apps_dir):
        manifest = read_properties_file(os.path.join(apps_dir, app_name, MANIFEST))
        jobs.extend(get_jobs(app_name, get_platforms(manifest, sdk_platforms)))
    if len(jobs) > MATRIX_MAX_JOBS:
        raise ValueError(f"{len(jobs)} build jobs, GitHub Actions allows {MATRIX_MAX_JOBS} in a matrix")
    return {"include": jobs}


def get_warm_jobs(matrix_json, app_name):
    """The jobs of an app that fill a cache for the jobs of the other apps: its ESP32 platforms (compiler cache)
    and the platforms that are cross-compiled in a container (container image)"""
    return [job for job in matrix_json["include"]
            if job["app_name"] == app_name and (not is_simulator_platform(job["platform"]) or job["platform"] in CONTAINER_PLATFORMS)]


def matrix(apps_dir, warm_cache_app=None):
    """Prints the matrix, or writes it to the GITHUB_OUTPUT file when that is set.
    With a warm cache app, warm_matrix has the jobs of that app that fill a cache (see get_warm_jobs()), or is empty."""
    matrix_json = get_matrix(apps_dir)
    outputs = {"matrix": json.dumps(matrix_json)}
    if warm_cache_app:
        warm_jobs = get_warm_jobs(matrix_json, warm_cache_app)
        # Empty without jobs, as a matrix needs at least one
        outputs["warm_matrix"] = json.dumps({"include": warm_jobs}) if warm_jobs else ""
    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a") as file:
            for key, value in outputs.items():
                file.write(f"{key}={value}\n")
    else:
        for key, value in outputs.items():
            print(f"{key}={value}")
