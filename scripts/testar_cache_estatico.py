"""Política de cache; testes isolados sem Flask, banco ou rede."""
if __name__ == "__main__":
    from suporte_testes import executar_arquivo
    raise SystemExit(executar_arquivo(__file__))

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from conasems.mensageria.static_cache import (
    STATIC_FILES, NO_STORE, REVALIDATE, VERSIONED, asset_version,
    static_url_defaults, response_cache_control,
)


class Args(dict):
    def getlist(self, key):
        return self.get(key, [])


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.file = self.root / "css/admin.css"
        self.file.parent.mkdir()
        self.file.write_text("body {}")

    def cache(self, **kwargs):
        data = dict(endpoint="admin.static", filename="css/admin.css",
                    method="GET", status=200, args=Args())
        data.update(kwargs)
        return response_cache_control(self.root, **data)

    def test_all_listed_assets_exist_in_project(self):
        project = Path(__file__).resolve().parents[1]
        root = project / "src/conasems/mensageria/admin/static"
        for name in STATIC_FILES:
            self.assertTrue(asset_version(root, name), name)

    def test_url_versions_change_with_content(self):
        values = {"filename": "css/admin.css"}
        static_url_defaults(self.root, "admin.static", values)
        old = values["v"]
        self.file.write_text("body { color: red; }")
        new = {"filename": "css/admin.css"}
        static_url_defaults(self.root, "admin.static", new)
        self.assertNotEqual(old, new["v"])
        self.assertEqual(self.cache(args=Args(v=[old])), NO_STORE)
        self.assertEqual(self.cache(args=Args(v=[new["v"]])), VERSIONED)
        static_url_defaults(self.root, "admin.static", values)
        self.assertEqual(values["v"], old)

    def test_cache_versions_and_revalidation(self):
        v = asset_version(self.root, "css/admin.css")
        for method in ("GET", "HEAD"):
            for status in (200, 304):
                self.assertEqual(self.cache(method=method, status=status), REVALIDATE)
                self.assertEqual(self.cache(method=method, status=status,
                                            args=Args(v=[v])), VERSIONED)
        for args in (Args(v=["wrong"]), Args(v=[v, v]), Args(v=[v], token=["x"])):
            self.assertEqual(self.cache(args=args), NO_STORE)

    def test_dynamic_and_error_responses_not_cached(self):
        for endpoint in (None, "admin.login", "admin.contacts", "admin.finance",
                         "admin.export_recipients"):
            self.assertEqual(self.cache(endpoint=endpoint), NO_STORE)
        for status in (206, 302, 400, 403, 404, 500):
            self.assertEqual(self.cache(status=status), NO_STORE)
        self.assertEqual(self.cache(method="POST"), NO_STORE)
        self.assertTrue(VERSIONED.startswith("private,"))
        self.assertNotIn("public", VERSIONED)
        self.assertIn("immutable", VERSIONED)

    def test_unknown_paths_and_symlinks(self):
        unknown = self.root / "css/private.csv"
        unknown.write_text("synthetic")
        for name in ("css/private.csv", "../css/admin.css", "css/../css/admin.css", None):
            self.assertIsNone(asset_version(self.root, name))
            self.assertEqual(self.cache(filename=name), NO_STORE)
        self.file.unlink()
        self.file.symlink_to(unknown)
        self.assertIsNone(asset_version(self.root, "css/admin.css"))
        self.assertEqual(self.cache(), NO_STORE)
        self.file.unlink()
        self.assertEqual(self.cache(), NO_STORE)

    def test_url_other_endpoints_unchanged(self):
        values = {"filename": "css/admin.css"}
        static_url_defaults(self.root, "admin.report", values)
        self.assertEqual(values, {"filename": "css/admin.css"})
