import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from apppublisher.purge import get_purge_urls, purge
from apppublisher.s3 import get_endpoint_url, get_upload_args, is_index_file
from apppublisher.pages import publish_pages
from apppublisher.manifest import get_translations
from apppublisher.matrix import get_jobs, get_matrix, get_warm_jobs
from apppublisher.merge import merge
from apppublisher.release import PAGE_SIZE, get_list_file_name, get_list_locales, manifest_config_to_flat_json, write_list_pages
from apppublisher.versions import bump_version


def make_app(index, platforms):
    return {
        "appId": f"test.app{index:03}",
        "appName": f"App {index:03}",
        "appVersionCode": 1,
        "shortDescription": "Test",
        "targetPlatforms": platforms,
    }


def read(directory, name):
    with open(os.path.join(directory, name)) as file:
        return json.load(file)


def make_manifest(**extra):
    return {
        "id": "test.app",
        "version.code": "1",
        "name": "Clock",
        "description.short": "Shows the time",
        **extra,
    }


class TranslationTest(unittest.TestCase):
    def test_translations_are_collected(self):
        manifest = make_manifest(**{"name.de-DE": "Uhr", "name.ja": "時計", "description.short.de-DE": "Zeigt die Uhrzeit"})
        self.assertEqual(get_translations(manifest, "name"), {"de-DE": "Uhr", "ja": "時計"})
        self.assertEqual(get_translations(manifest, "description.short"), {"de-DE": "Zeigt die Uhrzeit"})
        # "description.short" is not a translation of "description"
        self.assertEqual(get_translations(manifest, "description"), {})

    def test_translations_are_in_the_json(self):
        app_json = manifest_config_to_flat_json(make_manifest(**{"name.ja-JP": "時計"}))
        self.assertEqual(app_json["appNameTranslations"], {"ja-JP": "時計"})
        self.assertNotIn("shortDescriptionTranslations", app_json)

    def test_app_name_translations_are_used_for_the_package(self):
        app_json = manifest_config_to_flat_json(make_manifest(**{"app.0.name.de-DE": "Uhr", "app.0.name.fr-FR": "Horloge", "name.fr-FR": "Pendule"}))
        self.assertEqual(app_json["appNameTranslations"], {"de-DE": "Uhr", "fr-FR": "Pendule"})

    def test_without_translations_the_json_is_unchanged(self):
        app_json = manifest_config_to_flat_json(make_manifest())
        self.assertNotIn("appNameTranslations", app_json)

    def test_too_long_name_is_rejected(self):
        # 11 characters of 3 bytes each: 33 bytes
        with self.assertRaises(SystemExit):
            manifest_config_to_flat_json(make_manifest(**{"name.ja-JP": "時" * 11}))


class ReleaseTest(unittest.TestCase):
    def test_list_is_paged(self):
        apps = [make_app(i, []) for i in range(PAGE_SIZE + 1)]
        with tempfile.TemporaryDirectory() as directory:
            write_list_pages(directory, {"sdkVersion": "1.0.0"}, apps, set())
            first = read(directory, "index.json")
            second = read(directory, "list_2.json")
            self.assertEqual((first["page"], first["pageCount"], first["appCount"]), (1, 2, PAGE_SIZE + 1))
            self.assertEqual(len(first["apps"]), PAGE_SIZE)
            self.assertEqual(len(second["apps"]), 1)

    def test_architecture_list_has_apps_that_support_it(self):
        apps = [make_app(1, []), make_app(2, ["esp32s3"]), make_app(3, ["esp32"])]
        with tempfile.TemporaryDirectory() as directory:
            write_list_pages(directory, {}, apps, set(), "esp32s3")
            listed = [app["id"] for app in read(directory, get_list_file_name(1, "esp32s3"))["apps"]]
            self.assertEqual(listed, ["test.app001", "test.app002"])

    def test_app_without_icon_is_marked(self):
        with tempfile.TemporaryDirectory() as directory:
            write_list_pages(directory, {}, [make_app(1, [])], {"test.app001"})
            self.assertIs(read(directory, "index.json")["apps"][0]["icon"], False)

    def test_index_files_are_recognized(self):
        for name in ("apps.json", "index.json", "list_2.json", "list-esp32s3-1.json"):
            self.assertTrue(is_index_file(name), name)
        for name in ("test.app.json", "test.app-1.app", "test.app-1-icon.svg"):
            self.assertFalse(is_index_file(name), name)


class TranslatedListTest(unittest.TestCase):
    def make_translated_app(self):
        app = make_app(1, [])
        app["appNameTranslations"] = {"de-DE": "Uhr", "ja": "時計"}
        app["shortDescriptionTranslations"] = {"de-DE": "Zeigt die Uhrzeit"}
        return app

    def test_locales_are_collected(self):
        self.assertEqual(get_list_locales([self.make_translated_app(), make_app(2, [])]), ["de-DE", "ja"])

    def test_translated_list_has_translations_and_falls_back(self):
        apps = [self.make_translated_app(), make_app(2, [])]
        with tempfile.TemporaryDirectory() as directory:
            write_list_pages(directory, {}, apps, set(), "esp32s3", "de-DE")
            page = read(directory, get_list_file_name(1, "esp32s3", "de-DE"))
            self.assertEqual(page["locale"], "de-DE")
            items = {item["id"]: item for item in page["apps"]}
            self.assertEqual((items["test.app001"]["name"], items["test.app001"]["description"]), ("Uhr", "Zeigt die Uhrzeit"))
            self.assertEqual((items["test.app002"]["name"], items["test.app002"]["description"]), ("App 002", "Test"))

    def test_language_translation_is_used_for_a_region(self):
        with tempfile.TemporaryDirectory() as directory:
            write_list_pages(directory, {}, [self.make_translated_app()], set(), "esp32s3", "ja-JP")
            self.assertEqual(read(directory, get_list_file_name(1, "esp32s3", "ja-JP"))["apps"][0]["name"], "時計")

    def test_translated_list_is_an_index_file(self):
        self.assertTrue(is_index_file(get_list_file_name(1, "esp32s3", "de-DE")))


def write_package(path, files):
    """A package like tt makes: folders before their contents"""
    import io, tarfile
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with tarfile.open(path, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        folders = sorted({os.path.dirname(name) for name in files if os.path.dirname(name)})
        for folder in folders:
            info = tarfile.TarInfo(folder + "/")
            info.type = tarfile.DIRTYPE
            tar.addfile(info)
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


def read_package(path):
    import tarfile
    with tarfile.open(path) as tar:
        return {info.name: tar.extractfile(info).read() for info in tar.getmembers() if info.isfile()}


class MatrixTest(unittest.TestCase):
    def test_every_platform_has_a_job_on_a_runner_of_its_operating_system(self):
        jobs = get_jobs("Clock", ["esp32", "esp32s3", "linux-aarch64", "linux-x86_64", "macos-arm64"])
        self.assertEqual([(job["platform"], job["runner"]) for job in jobs], [
            ("esp32", "ubuntu-latest"),
            ("esp32s3", "ubuntu-latest"),
            ("linux-aarch64", "ubuntu-24.04"),
            ("linux-x86_64", "ubuntu-24.04"),
            ("macos-arm64", "macos-latest"),
        ])

    def test_warm_jobs_are_the_esp_and_container_platforms_of_the_app(self):
        matrix = {"include": get_jobs("Hello", ["esp32", "linux-aarch64", "linux-x86_64", "macos-arm64"]) + get_jobs("Other", ["esp32s3"])}
        self.assertEqual([job["platform"] for job in get_warm_jobs(matrix, "Hello")], ["esp32", "linux-aarch64"])

    def test_unknown_simulator_platform_fails(self):
        with self.assertRaises(ValueError):
            get_jobs("Tool", ["linux-riscv64"])

    def test_all_means_the_platforms_of_the_sdk(self):
        with tempfile.TemporaryDirectory() as directory:
            for name, platforms in (("A", "all"), ("B", "esp32p4")):
                os.makedirs(os.path.join(directory, name))
                with open(os.path.join(directory, name, "manifest.properties"), "w") as file:
                    file.write(f"target.sdk=1.0.0\ntarget.platforms={platforms}\n")
            matrix = get_matrix(directory, lambda version: ["esp32", "linux-x86_64"])
            self.assertEqual([(job["app_name"], job["platform"]) for job in matrix["include"]], [("A", "esp32"), ("A", "linux-x86_64"), ("B", "esp32p4")])


class MergeTest(unittest.TestCase):
    def test_packages_of_an_app_are_merged(self):
        with tempfile.TemporaryDirectory() as directory:
            source = os.path.join(directory, "downloaded")
            common = {"manifest.properties": b"id=test", "icon.svg": b"<svg/>"}
            write_package(os.path.join(source, "A-esp32", "test.app"), {**common, "bin/esp32/a.elf": b"esp32"})
            write_package(os.path.join(source, "A-esp32s3", "test.app"), {**common, "bin/esp32s3/a.elf": b"esp32s3"})
            write_package(os.path.join(source, "A-macos-arm64", "test.app"), {**common, "bin/macos-arm64/a.so": b"macos"})
            write_package(os.path.join(source, "B-esp32", "other.app"), {"manifest.properties": b"id=other"})
            output = os.path.join(directory, "release")
            merge(source, output)
            self.assertEqual(sorted(os.listdir(output)), ["other.app", "test.app"])
            self.assertEqual(read_package(os.path.join(output, "test.app")), {
                **common, "bin/esp32/a.elf": b"esp32", "bin/esp32s3/a.elf": b"esp32s3", "bin/macos-arm64/a.so": b"macos",
            })

    def test_packages_with_different_files_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            source = os.path.join(directory, "downloaded")
            write_package(os.path.join(source, "esp32", "test.app"), {"manifest.properties": b"version.code=1"})
            write_package(os.path.join(source, "esp32s3", "test.app"), {"manifest.properties": b"version.code=2"})
            with self.assertRaises(SystemExit):
                merge(source, os.path.join(directory, "release"))


class S3Test(unittest.TestCase):
    def test_endpoint(self):
        keep = {name: os.environ.pop(name, None) for name in ("S3_ENDPOINT_URL", "CDN_ID")}
        try:
            self.assertIsNone(get_endpoint_url())
            os.environ["CDN_ID"] = "abc"
            self.assertEqual(get_endpoint_url(), "https://abc.r2.cloudflarestorage.com")
            os.environ["S3_ENDPOINT_URL"] = "https://s3.example.com"
            self.assertEqual(get_endpoint_url(), "https://s3.example.com")
            self.assertEqual(get_endpoint_url("https://other.example.com"), "https://other.example.com")
        finally:
            for name, value in keep.items():
                os.environ.pop(name, None)
                if value is not None:
                    os.environ[name] = value


    def test_json_files_are_cached_briefly(self):
        self.assertEqual(get_upload_args("index.json"), {"CacheControl": "public, max-age=60"})
        self.assertEqual(get_upload_args("test.app-1.app"), {})


class PurgeTest(unittest.TestCase):
    def test_urls(self):
        urls = get_purge_urls(["b.json", "a.app"], "0.8.0", "apps", "https://cdn.example.com/")
        self.assertEqual(urls, ["https://cdn.example.com/apps/0.8.0/a.app", "https://cdn.example.com/apps/0.8.0/b.json"])

    def test_without_token_nothing_happens(self):
        keep = {name: os.environ.pop(name, None) for name in ("CLOUDFLARE_ZONE_ID", "CLOUDFLARE_PURGE_CACHE_TOKEN")}
        try:
            with tempfile.TemporaryDirectory() as directory:
                purge(directory, "0.8.0", "apps")
        finally:
            for name, value in keep.items():
                if value is not None:
                    os.environ[name] = value


class PagesTest(unittest.TestCase):
    def test_files_are_copied_to_the_bucket_layout(self):
        with tempfile.TemporaryDirectory() as source, tempfile.TemporaryDirectory() as site:
            Path(source, "index.json").write_text("{}")
            publish_pages(source, "0.8.0", site)
            self.assertTrue(Path(site, "apps", "0.8.0", "index.json").is_file())
            self.assertTrue(Path(site, ".nojekyll").is_file())


class VersionTest(unittest.TestCase):
    def test_bump(self):
        self.assertEqual(bump_version("0.10.0", "major"), "1.0.0")
        self.assertEqual(bump_version("0.10.0", "minor"), "0.11.0")
        self.assertEqual(bump_version("0.10.0", "patch"), "0.10.1")


if __name__ == "__main__":
    unittest.main()
