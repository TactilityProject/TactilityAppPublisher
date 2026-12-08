# License: Apache License v2
"""Turns a folder of .app files into the index files of an app catalog"""

import json
import os
import re
import subprocess
import sys
from datetime import datetime, UTC

from .manifest import get_icons, get_manifest, get_translations


def get_versioned_file_name(manifest):
    app_id = manifest["id"]
    version_code = manifest["version.code"]
    return f"{app_id}-{version_code}.app"

def get_os_version(manifest):
    sdk = manifest.get("target.sdk", "")
    if not sdk:
        print(f"ERROR: No target.sdk in the package of {manifest.get('id', '?')}: build it with tt and the SDK tools of 0.8.0 or newer")
        sys.exit(1)
    # Remove trailing hyphen suffix if present
    if "-" in sdk:
        return sdk.rsplit("-", 1)[0].strip()
    else:
        return sdk

# A release SDK (1.2.0) or a beta SDK (1.2.0-beta.3). Other SDKs, such as -dev, are overwritten, so their apps aren't published.
PUBLISHED_SDK_PATTERN = re.compile(r"^([0-9]+)\.([0-9]+)\.[0-9]+(-beta\.[0-9]+)?$")

def get_catalog_folder(sdk_version):
    """The catalog of the apps that are built against an SDK version, which the firmware of that version reads:
    stable/<major> for a release, beta/<major> for a beta, with major and minor before 1.0.0 (stable/0.8).
    @return None when apps of this SDK version aren't published"""
    match = PUBLISHED_SDK_PATTERN.match(sdk_version)
    if match is None:
        return None
    major, minor, beta = match.groups()
    channel = "beta" if beta else "stable"
    line = f"0.{minor}" if major == "0" else major
    return f"{channel}/{line}"

def get_catalog_folders(manifest_map):
    """The catalog folders of the apps, with None for apps that aren't published"""
    return {get_catalog_folder(manifest.get("target.sdk", "")) for manifest in manifest_map.values()}

def check_and_get_sdk_version(manifest_map):
    """Ensure all apps target the same (simplified) SDK version and return it."""
    versions = {get_os_version(manifest) for manifest in manifest_map.values()}
    if len(versions) != 1:
        print(f"ERROR: Apps target multiple SDK versions: {sorted(versions)}. All apps must target the same SDK version.")
        sys.exit(1)
    return next(iter(versions))

def get_git_commit_hash():
    return subprocess.check_output(['git', 'rev-parse', 'HEAD']).decode('ascii').strip()

SHORT_DESCRIPTION_MAX_LENGTH = 32
# The size of the name in the firmware (APP_MANIFEST_NAME_LENGTH), in UTF-8 bytes. A launcher tile shows fewer characters.
NAME_MAX_BYTES = 32

def check_translations(app_id, key, translations, max_length, unit, measure):
    """Exits when a translated value is empty, too long or has control characters"""
    for locale, value in translations.items():
        if not value:
            print(f"ERROR: {key}.{locale} of {app_id} is empty")
            sys.exit(1)
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            print(f"ERROR: {key}.{locale} of {app_id} has control characters")
            sys.exit(1)
        if max_length is not None and measure(value) > max_length:
            print(f"ERROR: {key}.{locale} of {app_id} is {measure(value)} {unit}, at most {max_length} are allowed")
            sys.exit(1)

def get_requires_ram(manifest):
    """Parse "requires.ram" (whole megabytes with an "M" suffix, e.g. "2M") into megabytes. Absent means 0."""
    value = manifest.get("requires.ram")
    if value is None:
        return 0
    value = value.strip()
    if len(value) < 2 or not value.endswith("M") or not value[:-1].isdigit() or int(value[:-1]) > 255:
        print(f"ERROR: Invalid requires.ram \"{value}\" in {manifest.get('id', '?')}: expected whole megabytes with an M suffix (e.g. 2M), at most 255M")
        sys.exit(1)
    return int(value[:-1])

def manifest_config_to_flat_json(manifest):
    """Convert a flat (V2) manifest dict into a flat JSON-like dict.

    Expected keys:
        id -> appId
        version.name -> appVersionName
        version.code -> appVersionCode (int)
        name -> appName
        description -> appDescription (optional; default "")
        target.sdk -> targetSdk
        target.platforms -> targetPlatforms (comma-separated list)
        requires.device.id -> requiresDeviceId (comma-separated list, optional; default [])
        requires.ram -> requiresRam (megabytes, optional; default 0)
        description.short -> shortDescription (required)
        name.<locale> or app.0.name.<locale> -> appNameTranslations (optional; only when there are any)
        description.<locale> -> appDescriptionTranslations (optional; only when there are any)
        description.short.<locale> -> shortDescriptionTranslations (optional; only when there are any)

    Unknown/missing values fall back to sensible defaults per requirements.
    """
    # Map values
    app_id = manifest.get("id", "")
    app_version_name = manifest.get("version.name", "")
    app_version_code_raw = manifest.get("version.code", "0")
    app_name = manifest.get("name", "")
    app_description = manifest.get("description", "") or ""
    short_description = manifest.get("description.short", "")
    if not short_description:
        print(f"ERROR: Missing description.short in {app_id}")
        sys.exit(1)
    if len(short_description) > SHORT_DESCRIPTION_MAX_LENGTH:
        print(f"ERROR: description.short of {app_id} is {len(short_description)} characters, at most {SHORT_DESCRIPTION_MAX_LENGTH} are allowed")
        sys.exit(1)

    # The package name, else the name of its first app, which the launcher shows
    name_translations = {**get_translations(manifest, "app.0.name"), **get_translations(manifest, "name")}
    check_translations(app_id, "name", name_translations, NAME_MAX_BYTES, "bytes", lambda value: len(value.encode("utf-8")))
    description_translations = get_translations(manifest, "description")
    check_translations(app_id, "description", description_translations, None, "", len)
    short_description_translations = get_translations(manifest, "description.short")
    check_translations(app_id, "description.short", short_description_translations, SHORT_DESCRIPTION_MAX_LENGTH, "characters", len)

    # Coerce version code to int safely
    try:
        app_version_code = int(str(app_version_code_raw).strip())
    except Exception:
        app_version_code = 0

    target_sdk = manifest.get("target.sdk", "")
    platforms_raw = manifest.get("target.platforms", "")
    target_platforms = [p.strip() for p in str(platforms_raw).split(",") if p.strip()] if platforms_raw is not None else []
    # An empty list means every platform
    if target_platforms == ["all"]:
        target_platforms = []

    requires_device_id_raw = manifest.get("requires.device.id", "")
    requires_device_id = [d.strip() for d in str(requires_device_id_raw).split(",") if d.strip()]
    requires_ram = get_requires_ram(manifest)

    filename = get_versioned_file_name(manifest)
    app_json = {
        "appId": app_id,
        "appVersionName": app_version_name,
        "appVersionCode": app_version_code,
        "appName": app_name,
        "appDescription": app_description,
        "shortDescription": short_description,
        "targetSdk": target_sdk,
        "targetPlatforms": target_platforms,
        "requiresDeviceId": requires_device_id,
        "requiresRam": requires_ram,
        "file": filename
    }
    # Only present when there are translations, so older readers see the same JSON as before
    for json_key, translations in (
        ("appNameTranslations", name_translations),
        ("appDescriptionTranslations", description_translations),
        ("shortDescriptionTranslations", short_description_translations),
    ):
        if translations:
            app_json[json_key] = translations
    return app_json

PAGE_SIZE = 20
SIMULATOR_PLATFORMS = ["linux-x86_64", "linux-aarch64", "macos-arm64", "macos-x86_64"]

def get_list_file_name(page, arch=None, locale=None):
    """All apps: index.json, list_2.json, list_3.json and so on. One architecture: list-[arch]-1.json, list-[arch]-2.json and so on.
    One architecture in a language: list-[arch]-[locale]-1.json and so on."""
    if arch is not None:
        return f"list-{arch}-{locale}-{page}.json" if locale is not None else f"list-{arch}-{page}.json"
    return "index.json" if page == 1 else f"list_{page}.json"

def get_details_file_name(app_id):
    return f"{app_id}.json"

def get_icon_file_name(app_id, version_code, mono):
    """The version code is in the name, so a new version of an app has a new icon file, which a cache can't confuse with the old one"""
    return f"{app_id}-{version_code}-icon-mono.svg" if mono else f"{app_id}-{version_code}-icon.svg"

def get_list_locales(app_jsons):
    """The locales that an app name or short description is translated to, sorted"""
    locales = set()
    for app in app_jsons:
        locales.update(app.get("appNameTranslations", {}))
        locales.update(app.get("shortDescriptionTranslations", {}))
    return sorted(locales)

def translate(translations, value, locale):
    """The translation for the locale ("de-DE"), else for its language ("de"), else the value"""
    if locale is None:
        return value
    return translations.get(locale) or translations.get(locale.split("-")[0]) or value

def write_list_pages(app_directory, header, app_jsons, apps_without_icon, arch=None, locale=None):
    """Write the pages of a list. Items only have what a list needs, with short keys to keep it small.
    A page has no links: its number is page and the last one is pageCount, and the file names follow from those.
    With an arch, the list has the apps that support it. Apps without target platforms support every one.
    With a locale, the names and descriptions are translated where the app has a translation.
    An app has "icon": false when it has no icon. Without the key, an app is assumed to have one."""
    items = []
    for app in app_jsons:
        if arch is not None and app["targetPlatforms"] and arch not in app["targetPlatforms"]:
            continue
        item = {
            "id": app["appId"],
            "name": translate(app.get("appNameTranslations", {}), app["appName"], locale),
            "version": app["appVersionCode"],
            "description": translate(app.get("shortDescriptionTranslations", {}), app["shortDescription"], locale),
        }
        if app["appId"] in apps_without_icon:
            item["icon"] = False
        items.append(item)
    items.sort(key=lambda item: item["name"].lower())
    page_count = max(1, -(-len(items) // PAGE_SIZE))
    for page in range(1, page_count + 1):
        page_items = items[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]
        write_json(os.path.join(app_directory, get_list_file_name(page, arch, locale)), {
            **header,
            **({"arch": arch} if arch is not None else {}),
            **({"locale": locale} if locale is not None else {}),
            "page": page,
            "pageCount": page_count,
            "appCount": len(items),
            "apps": page_items,
        })

def write_details(app_directory, app_json, icons):
    """Write [appid].json with the full manifest data, and the icons next to it"""
    app_id = app_json["appId"]
    for mono, name in ((False, "icon.svg"), (True, "icon_mono.svg")):
        if name in icons:
            with open(os.path.join(app_directory, get_icon_file_name(app_id, app_json["appVersionCode"], mono)), "wb") as f:
                f.write(icons[name])
    write_json(os.path.join(app_directory, get_details_file_name(app_id)), app_json)

def write_json(filepath, data):
    text = json.dumps(data)
    with open(filepath, 'w') as f:
        f.write(text)


def release(app_directory, catalog_path="catalog.txt"):
    """Creates apps.json, the list pages and the details files next to the .app files, and renames the .app files.
    Writes the catalog folder to catalog_path, which is empty when the apps aren't published.
    @return the catalog folder, or None"""
    manifest_map = {}
    if os.path.exists(app_directory):
        for file in os.listdir(app_directory):
            if file.endswith(".app"):
                file_path = os.path.join(app_directory, file)
                manifest_map[file_path] = get_manifest(file_path)
    if not manifest_map:
        print(f"ERROR: No .app files in {app_directory}")
        sys.exit(1)
    for file_path, manifest in manifest_map.items():
        if manifest is None:
            print(f"ERROR: No readable manifest.properties in {file_path}")
            sys.exit(1)
    # All bundled apps must target the same SDK version, without its suffix, and belong to the same catalog
    sdk_version = check_and_get_sdk_version(manifest_map)
    print(f"SDK version: {sdk_version}")
    catalog_folders = get_catalog_folders(manifest_map)
    if len(catalog_folders) != 1:
        print(f"ERROR: Apps belong to multiple catalogs: {sorted(str(folder) for folder in catalog_folders)}. Build all apps against the same release or beta SDK.")
        sys.exit(1)
    catalog_folder = next(iter(catalog_folders))
    with open(catalog_path, "w") as f:
        f.write(catalog_folder or "")
    if catalog_folder is None:
        print("Catalog: none, only apps that are built against a release or beta SDK are published")
    else:
        print(f"Catalog: {catalog_folder}")
    output_json = {
        "sdkVersion": sdk_version,
        "created": datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ'),
        "gitCommit": get_git_commit_hash(),
        "apps": []
    }
    apps_without_icon = set()
    # Rename files and collect manifest data into output json object
    for file_path in manifest_map.keys():
        print(f"Processing {file_path}: {manifest_map[file_path]}")
        manifest = manifest_map[file_path]
        manifest_json = manifest_config_to_flat_json(manifest)
        output_json["apps"].append(manifest_json)
        icons = get_icons(file_path)
        if not icons:
            apps_without_icon.add(manifest_json["appId"])
        write_details(app_directory, manifest_json, icons)
        release_file_name = get_versioned_file_name(manifest)
        renamed_file_path = os.path.join(app_directory, release_file_name)
        os.rename(file_path, renamed_file_path)
        print(f"Renamed {file_path} to {renamed_file_path}")
    write_json(os.path.join(app_directory, "apps.json"), {**output_json, "apps": [{**{k: v for k, v in app.items() if k != "shortDescription"}, "appDescription": app["shortDescription"]} for app in output_json["apps"]]})
    list_header = {key: value for key, value in output_json.items() if key != "apps"}
    write_list_pages(app_directory, list_header, output_json["apps"], apps_without_icon)
    architectures = sorted({platform for app in output_json["apps"] for platform in app["targetPlatforms"]} | set(SIMULATOR_PLATFORMS))
    # The lists of an architecture say which translated lists there are, so a device can download the one of its language
    locales = get_list_locales(output_json["apps"])
    arch_list_header = {**list_header, "locales": locales} if locales else list_header
    for arch in architectures:
        write_list_pages(app_directory, arch_list_header, output_json["apps"], apps_without_icon, arch)
        for locale in locales:
            write_list_pages(app_directory, list_header, output_json["apps"], apps_without_icon, arch, locale)
    return catalog_folder
