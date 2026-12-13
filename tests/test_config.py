"""Keep credentials and generated state in a temporary private local directory."""
import builtins
import os
import runpy
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from stock_agent import config


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ConfigLayoutTests(unittest.TestCase):
    def test_local_dir_is_under_project_root(self):
        self.assertEqual(config.LOCAL_DIR, config.ROOT / "local")


class LocalSettingsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.local = self.root / "local"
        for replacement in (
            patch.object(config, "ROOT", self.root),
            patch.object(config, "LOCAL_DIR", self.local, create=True),
            patch.dict(os.environ, {}, clear=True),
        ):
            replacement.start()
            self.addCleanup(replacement.stop)

    def write_env(self, path, content, encoding="utf-8"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding=encoding)
        return path

    def test_default_settings_use_only_local_env(self):
        self.write_env(self.root / ".env", "DEEPSEEK_API_KEY=unit-test-root-value\nPORT=9001\n")
        self.write_env(self.local / ".env", "DEEPSEEK_API_KEY=unit-test-local-value\nPORT=9002\n")

        settings = config.load_settings()

        self.assertEqual(settings["DEEPSEEK_API_KEY"], "unit-test-local-value")
        self.assertEqual(settings["PORT"], "9002")

    def test_missing_local_env_does_not_read_root_env(self):
        self.write_env(
            self.root / ".env",
            "DEEPSEEK_API_KEY=unit-test-root-model\nHITHINK_API_KEY=unit-test-root-market\n",
        )

        settings = config.load_settings()

        self.assertEqual(settings, config.DEFAULTS)
        self.assertEqual(settings["DEEPSEEK_API_KEY"], "")
        self.assertEqual(settings["HITHINK_API_KEY"], "")

    def test_missing_env_uses_empty_credential_defaults(self):
        settings = config.load_settings()

        self.assertEqual(settings, config.DEFAULTS)
        self.assertEqual(settings["DEEPSEEK_API_KEY"], "")
        self.assertEqual(settings["HITHINK_API_KEY"], "")

    def test_explicit_path_overrides_default_location(self):
        self.write_env(self.local / ".env", "DEEPSEEK_API_KEY=unit-test-local-value\n")
        chosen = self.write_env(
            self.root / "chosen" / "settings.env",
            "DEEPSEEK_API_KEY=unit-test-chosen-value\nHITHINK_API_KEY=unit-test-chosen-market\n",
        )

        for path in (chosen, str(chosen)):
            with self.subTest(path_type=type(path).__name__):
                settings = config.load_settings(path=path)
                self.assertEqual(settings["DEEPSEEK_API_KEY"], "unit-test-chosen-value")
                self.assertEqual(settings["HITHINK_API_KEY"], "unit-test-chosen-market")

    def test_missing_explicit_path_does_not_fall_back_to_local_env(self):
        self.write_env(self.local / ".env", "DEEPSEEK_API_KEY=unit-test-local-value\n")

        settings = config.load_settings(path=self.root / "absent.env")

        self.assertEqual(settings, config.DEFAULTS)

    def test_environment_overrides_file_even_with_an_empty_value(self):
        self.write_env(
            self.local / ".env",
            "DEEPSEEK_API_KEY=unit-test-file-model\nHITHINK_API_KEY=unit-test-file-market\nPORT=9002\n",
        )
        with patch.dict(os.environ, {
            "DEEPSEEK_API_KEY": "  unit-test-process-model  ",
            "HITHINK_API_KEY": "",
            "PORT": " 9003 ",
        }):
            settings = config.load_settings()

        self.assertEqual(settings["DEEPSEEK_API_KEY"], "unit-test-process-model")
        self.assertEqual(settings["HITHINK_API_KEY"], "")
        self.assertEqual(settings["PORT"], "9003")

    def test_quoted_values_and_utf8_bom_are_supported(self):
        self.write_env(
            self.local / ".env",
            '# synthetic values only\nDEEPSEEK_API_KEY = "unit-test-model=quoted"\n'
            "HITHINK_API_KEY = 'unit-test-market=quoted'\nPORT = '9004'\n",
            encoding="utf-8-sig",
        )

        settings = config.load_settings()

        self.assertEqual(settings["DEEPSEEK_API_KEY"], "unit-test-model=quoted")
        self.assertEqual(settings["HITHINK_API_KEY"], "unit-test-market=quoted")
        self.assertEqual(settings["PORT"], "9004")

    def test_server_default_database_is_in_private_local_data(self):
        from stock_agent import server as server_module

        with patch.object(server_module, "ROOT", self.root), patch.object(
            server_module, "LOCAL_DIR", self.local, create=True
        ):
            server = server_module.create_server(port=0, settings={"MARKET_PROVIDER": "demo"})
        try:
            self.assertTrue((self.local / "data" / "assistant.sqlite3").is_file())
            self.assertFalse((self.root / "data" / "assistant.sqlite3").exists())
        finally:
            server.server_close()
            server.store.close()

    def test_app_sets_private_pycache_before_importing_project_modules(self):
        # Run a temporary copy with fake project imports, never the real app entrypoint.
        entrypoint = self.root / "app.py"
        entrypoint.write_text((PROJECT_ROOT / "app.py").read_text(encoding="utf-8"), encoding="utf-8")
        observed = []
        fake_modules = {
            "stock_agent.config": types.SimpleNamespace(load_settings=lambda: {}),
            "stock_agent.server": types.SimpleNamespace(create_server=lambda **kwargs: None),
        }
        original_import = builtins.__import__

        def import_with_layout_check(name, globals=None, locals=None, fromlist=(), level=0):
            if name in fake_modules:
                observed.append((name, sys.pycache_prefix))
                return fake_modules[name]
            return original_import(name, globals, locals, fromlist, level)

        with patch.object(sys, "pycache_prefix", None), patch(
            "builtins.__import__", side_effect=import_with_layout_check
        ):
            runpy.run_path(str(entrypoint), run_name="test_private_app_layout")

        self.assertEqual({name for name, _ in observed}, set(fake_modules))
        for name, prefix in observed:
            with self.subTest(module=name):
                self.assertEqual(prefix, str(self.local / "cache"))


if __name__ == "__main__":
    unittest.main()
