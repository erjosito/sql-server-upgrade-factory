import json
import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from app import create_app
from configuration import Configuration, ConfigurationError, flag, render_guest
from deploy import EXAMPLE_FILES, GUEST_FILES, RUNTIME_FILES, customer_settings, package
import deploy
from engine_factory import Azure, GateError, Store
from factory import Azure as BaseAzure


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.settings = {
            "AZURE_SUBSCRIPTION_ID": "11111111-1111-4111-8111-111111111111",
            "FACTORY_ARC_RESOURCE_GROUP": "example-arc",
            "FACTORY_COMPUTE_RESOURCE_GROUP": "example-compute",
            "FACTORY_SOURCE_HOST": "example-source",
            "FACTORY_OWNER_ID": "22222222-2222-4222-8222-222222222222",
            "FACTORY_LOCATION": "westeurope",
            "FACTORY_STORAGE_ACCOUNT": "exampleevidence",
        }

    def test_missing_and_injection_values_are_rejected(self):
        for key in self.settings:
            for value in ("", "value';throw 'injected", "value/../other", "value\n"):
                if value == "" and key in ("FACTORY_COMPUTE_RESOURCE_GROUP", "FACTORY_OWNER_ID", "FACTORY_LOCATION"):
                    continue
                with self.subTest(key=key, value=value), self.assertRaises(ConfigurationError):
                    Configuration.load({**self.settings, key: value}, require_executor=True)
        for key in ("AZURE_SUBSCRIPTION_ID", "FACTORY_OWNER_ID"):
            with self.assertRaises(ConfigurationError):
                Configuration.load({**self.settings, key: "00000000-0000-0000-0000-000000000000"})

    def test_explicit_flags_and_disposable_lab_opt_in(self):
        self.assertFalse(flag("FACTORY_EXECUTION_ENABLED", self.settings))
        for value in ("TRUE", "1", "", "yes"):
            with self.assertRaises(ConfigurationError):
                Configuration.load({**self.settings, "FACTORY_EXECUTION_ENABLED": value})
        Configuration.load({**self.settings, "FACTORY_EXECUTION_ENABLED": "true"})
        config = Configuration.load({"AZURE_SUBSCRIPTION_ID": self.settings["AZURE_SUBSCRIPTION_ID"],
                                     "FACTORY_STORAGE_ACCOUNT": "exampleevidence",
                                     "FACTORY_EXECUTION_ENABLED": "true"})
        self.assertEqual(config.source, "")
        Configuration.load({**self.settings, "FACTORY_EXECUTION_ENABLED": "true", "FACTORY_LAB_ENABLED": "true"})

    def test_discovery_only_needs_subscription_and_inventory_group(self):
        config = Configuration.load({key: self.settings[key] for key in
                                     ("AZURE_SUBSCRIPTION_ID", "FACTORY_ARC_RESOURCE_GROUP")})
        self.assertEqual(config.source, "")
        self.assertEqual(config.owner, "")
        self.assertEqual(config.storage, "")

    def test_missing_configuration_fails_before_creating_state_or_credentials(self):
        with patch.dict(os.environ, {}, clear=True), patch("app.Store") as store, patch("app.Azure") as azure:
            with self.assertRaises(ConfigurationError):
                create_app()
        store.assert_not_called()
        azure.assert_not_called()

    def test_guest_templates_use_exact_customer_ownership_and_evidence_destination(self):
        root = Path(__file__).parent
        with patch.dict(os.environ, self.settings):
            for name in GUEST_FILES[:2]:
                script = (root / "scripts" / name).read_text(encoding="utf-8")
                script = script.replace("# __TELEMETRY_EVIDENCE__", "")
                script = script.replace("# __COMPONENT_EVIDENCE__", "")
                script = script.replace("__QUERY_STORE_POST_START__", "")
                rendered = render_guest(script, "a" * 32, "assess")
                self.assertIn("$owner.factoryOwner -ne '22222222-2222-4222-8222-222222222222'", rendered)
                self.assertIn("$env:COMPUTERNAME -ne 'example-source'", rendered)
                self.assertNotIn("__OWNER_ID__", rendered)
                if name == "postmortem.ps1":
                    self.assertIn("exampleevidence.blob.core.windows.net", rendered)
            with self.assertRaises(ConfigurationError):
                render_guest("__UNKNOWN_MARKER__", "a" * 32)
            with self.assertRaises(ConfigurationError):
                render_guest("__RUN_ID__", "'; injected")

    def test_readonly_default_does_not_import_examples(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "factory.db")
            with patch.dict(os.environ, {"FACTORY_EXAMPLES_ENABLED": "false", "FACTORY_EXECUTION_ENABLED": "false"}):
                app = create_app(store, Mock())
            self.addCleanup(app.extensions["factory"].pool.shutdown)
            self.assertEqual(store.list(), [])

    def test_disposable_lab_gate_blocks_guest_and_bootstrap_before_arm(self):
        with patch.dict(os.environ, {**self.settings, "FACTORY_LAB_ENABLED": "false"}):
            for azure, action in ((Azure(), lambda client: client._guest("assess", {"id": "a" * 32, "kind": "instance-upgrade-v1"}, {})),
                                  (BaseAzure(), lambda client: client.execute("example-source", "assess"))):
                azure.arm = Mock()
                with self.assertRaises(GateError):
                    action(azure)
                azure.arm.assert_not_called()

    def test_missing_expert_is_explicit_and_never_uses_cloud_credentials(self):
        azure = BaseAzure()
        azure.credential = Mock()
        with patch.object(Path, "exists", return_value=False):
            with self.assertRaisesRegex(GateError, "Setup prerequisite"):
                azure.ask_expert("What prerequisites apply?", "assess")
        azure.credential.get_token.assert_not_called()

    def test_invalid_foundry_endpoint_is_rejected_before_credentials(self):
        azure = BaseAzure()
        azure.credential = Mock()
        record = {"projectEndpoint": "https://example.invalid/collect-token",
                  "agentName": "test", "agentVersion": "1", "knowledgeSha256": "a" * 64}
        with patch.object(Path, "exists", return_value=True), patch.object(Path, "read_text", return_value=json.dumps(record)):
            with self.assertRaisesRegex(GateError, "Invalid customer Foundry"):
                azure.ask_expert("What prerequisites apply?", "assess")
        azure.credential.get_token.assert_not_called()

    def test_cloud_requires_strong_resolved_persistent_secrets(self):
        for password, secret in (("x" * 40, ""), ("weak", "x" * 40),
                                 ("x" * 40, "@Microsoft.KeyVault(SecretUri=https://example.invalid/secret)")):
            with patch.dict(os.environ, {"WEBSITE_SITE_NAME": "synthetic-webapp",
                                         "FACTORY_PASSWORD": password, "FACTORY_SESSION_SECRET": secret}):
                with self.assertRaises(RuntimeError):
                    create_app(azure=Mock())


class DeploymentTests(unittest.TestCase):
    setUp = ConfigurationTests.setUp
    def test_deployment_settings_reject_unknown_keys_and_force_safe_flags(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            allowed = {key: value for key, value in self.settings.items() if key in deploy.SETTING_NAMES}
            path.write_text(json.dumps(allowed), encoding="utf-8")
            settings = customer_settings(path)
            for name in ("FACTORY_EXECUTION_ENABLED", "FACTORY_LAB_ENABLED", "FACTORY_EXAMPLES_ENABLED"):
                self.assertEqual(settings[name], "false")
            for name in ("FACTORY_COMPUTE_RESOURCE_GROUP", "FACTORY_OWNER_ID", "FACTORY_LOCATION"):
                path.write_text(json.dumps({**allowed, name: self.settings[name]}), encoding="utf-8")
                with self.assertRaises(ConfigurationError):
                    customer_settings(path)
            path.write_text(json.dumps({**self.settings, "FACTORY_EXECUTION_ENABLED": "true"}), encoding="utf-8")
            with self.assertRaises(ConfigurationError):
                customer_settings(path)

    def test_allowlisted_package_excludes_private_files_and_requires_real_registration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for relative in (*RUNTIME_FILES, *EXAMPLE_FILES,
                             *(str(Path("scripts") / name) for name in GUEST_FILES),
                             str(Path("docs") / "machine-configuration-dbatools.md"),
                             str(Path("agents") / "sql-upgrade-expert.md"),
                             str(Path("data") / "assessment-cases" / "synthetic-blocked-assessment.json")):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("synthetic packaging test", encoding="utf-8")
            for relative in ("private-password.json", "state.db", ".env", "operator-access.json"):
                (root / relative).write_text("do not package", encoding="utf-8")
            archive = root / "controller.zip"
            package(archive, root)
            with zipfile.ZipFile(archive) as zipped:
                self.assertNotIn(".env", zipped.namelist())
                self.assertFalse(any("password" in name or "access" in name or name.endswith(".db")
                                     for name in zipped.namelist()))
            with self.assertRaisesRegex(ConfigurationError, "Setup prerequisite"):
                package(archive, root, require_expert=True)
            registration = root / "agents" / "deployment.json"
            registration.write_text(json.dumps({"knowledgeSha256": "stale"}), encoding="utf-8")
            with self.assertRaisesRegex(ConfigurationError, "stale"):
                package(archive, root)

    def test_current_source_package_contains_new_modules_not_tests_or_genuine_demo_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "controller.zip"
            package(archive)
            with zipfile.ZipFile(archive) as zipped:
                names = zipped.namelist()
                self.assertFalse(any(name.startswith("operator_tools/") for name in names))
                self.assertIn("discovery.py", names)
                self.assertIn("planning.py", names)
                self.assertIn("component_coverage.py", names)
                self.assertIn("regression.py", names)
                self.assertIn("application_validation.py", names)
                self.assertIn("monitoring.py", names)
                self.assertIn("azure_reads.py", names)
                self.assertIn("arc_features.py", names)
                self.assertIn("machine_configuration.py", names)
                self.assertIn("docs/machine-configuration-dbatools.md", names)
                self.assertNotIn("knowledge/machine-configuration-dbatools.md", names)
                self.assertIn("static/arc-features.js", names)
                self.assertIn("static/monitoring.js", names)
                self.assertIn("static/favicon.svg", names)
                self.assertIn("examples/orders/app.py", names)
                self.assertIn("examples/orders/README.md", names)
                self.assertIn("examples/orders/requirements.txt", names)
                self.assertIn("LICENSE", names)
                self.assertIn("scripts/component-evidence.ps1", names)
                self.assertIn("static/component-evidence.js", names)
                self.assertIn("static/regression.js", names)
                self.assertIn("static/application-validation.js", names)
                self.assertIn("knowledge/COMPONENT-UPGRADES.md", names)
                self.assertNotIn("agents/deployment.json", names)
                self.assertIn("data/assessment-cases/synthetic-blocked-assessment.json", names)
                self.assertFalse(any("test" in name.lower() or "verified.json" in name
                                     or name.endswith((".db", ".bak", ".log")) for name in names))
                extracted = Path(directory) / "extracted"
                zipped.extractall(extracted)
            code = (
                "import sys; sys.path.insert(0,sys.argv[1]); "
                "from app import create_app; from unittest.mock import Mock; "
                "app=create_app(azure=Mock()); "
                "assert app.test_client().get('/health').json == {'status':'ok'}; "
                "assert len(app.test_client().get('/api/application-example/source').json['files']) == 2; "
                "app.extensions['factory'].pool.shutdown()"
            )
            result = subprocess.run([sys.executable, "-I", "-c", code, str(extracted)],
                                    cwd=extracted, capture_output=True, text=True,
                                    env={**os.environ, "FACTORY_EXECUTION_ENABLED": "false",
                                         "FACTORY_EXAMPLES_ENABLED": "false", "WEBSITE_SITE_NAME": "",
                                         "FACTORY_STATE_DIR": str(Path(directory) / "state")})
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_application_sources_have_no_literal_environment_ids_or_deployment_endpoints(self):
        root = Path(__file__).parent
        files = [root / name for name in (*RUNTIME_FILES, "deploy.py", "provision_expert.py", "README.md",
                                         "customer-settings.example.json")]
        files += [path for path in (root / "scripts").glob("*.ps1")
                  if not path.name.lower().startswith("test-")]
        files += list((root / "agents").glob("*.md"))
        files += list((root / "data" / "assessment-cases").glob("*.json"))
        for folder, suffix in (("templates", "*.html"), ("static", "*.js"), ("knowledge", "*.md")):
            files += [path for path in (root / folder).glob(suffix) if not path.name.endswith(".test.js")]
        uuid_pattern = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
        endpoint_pattern = r"https://[a-z0-9-]+\.(?:azurewebsites\.net|blob\.core\.windows\.net|services\.ai\.azure\.com)"
        for path in files:
            with self.subTest(path=path.name):
                content = path.read_text(encoding="utf-8")
                # Microsoft media download identifiers are publisher URLs, not deployment identities.
                content = re.sub(r"https://download\.microsoft\.com/[^\s'\"]+", "", content)
                # The fixed public package feed identifies a publisher, not customer infrastructure.
                content = re.sub(
                    r"https://ms-feed-25\.pkgs\.visualstudio\.com/[a-f0-9-]+/"
                    r"_packaging/[a-f0-9-]+/nuget/v3/flat2/", "", content)
                self.assertIsNone(re.search(uuid_pattern, content, re.IGNORECASE))
                self.assertIsNone(re.search(endpoint_pattern, content, re.IGNORECASE))

    def test_test_fixtures_use_conspicuously_synthetic_not_opaque_environment_uuids(self):
        root = Path(__file__).parent
        files = [*root.glob("test_*.py"), root / "run_tests.py", *(root / "static").glob("*.test.js")]
        files += [*(root / "scripts").glob("test-*.ps1"), *(root / "scripts").glob("Test-*.ps1")]
        for path in files:
            for value in re.findall(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",
                                    path.read_text(encoding="utf-8"), re.IGNORECASE):
                with self.subTest(path=path.name, identifier=value):
                    parts = value.split("-")
                    digit = parts[0][0]
                    self.assertIn(digit, "0123456789")
                    self.assertEqual(parts[0], digit * 8)
                    self.assertEqual(parts[1], digit * 4)
                    self.assertIn(parts[2], (digit * 4, "4" + digit * 3))
                    self.assertIn(parts[3], (digit * 4, "8" + digit * 3))
                    self.assertEqual(parts[4], digit * 12)

    def test_apply_only_touches_explicit_webapp_and_keeps_native_flags_off(self):
        with tempfile.TemporaryDirectory() as directory:
            settings_path = Path(directory) / "settings.json"
            settings_path.write_text(json.dumps({"AZURE_SUBSCRIPTION_ID": self.settings["AZURE_SUBSCRIPTION_ID"]}),
                                     encoding="utf-8")
            written = {}
            def fake_az(*args):
                if args[:2] == ("webapp", "show"):
                    return {"reserved": True, "identity": {"principalId": "synthetic-principal"}}
                if "--settings" in args:
                    path = args[args.index("--settings") + 1][1:]
                    written.update(json.loads(Path(path).read_text(encoding="utf-8")))
            argv = ["deploy.py", "--settings-file", str(settings_path), "--package",
                    str(Path(directory) / "app.zip"), "--apply",
                    "--controller-resource-group", "customer-controller", "--app-name", "customer-app"]
            with patch("sys.argv", argv), patch.dict(os.environ, {
                    "FACTORY_PASSWORD": "p" * 40, "FACTORY_SESSION_SECRET": "s" * 40,
                    "FACTORY_CONTROLLER_SUBSCRIPTION_ID": self.settings["AZURE_SUBSCRIPTION_ID"]}), \
                    patch("deploy.az", side_effect=fake_az) as azure, patch("deploy.package"), \
                    contextlib.redirect_stdout(io.StringIO()):
                deploy.main()
            for name in ("FACTORY_EXECUTION_ENABLED", "FACTORY_LAB_ENABLED", "FACTORY_EXAMPLES_ENABLED"):
                self.assertEqual(written[name], "false")
            for call in azure.call_args_list:
                self.assertEqual(call.args[0], "webapp")
                self.assertIn("customer-controller", call.args)
                self.assertIn("customer-app", call.args)
                self.assertIn(self.settings["AZURE_SUBSCRIPTION_ID"], call.args)
                self.assertNotIn("access-restriction", call.args)
                self.assertNotIn("role", call.args)
            setting_call = next(call for call in azure.call_args_list if "--settings" in call.args)
            self.assertTrue(setting_call.args[-1].startswith("@"), "Protected settings must not be CLI argument values")


if __name__ == "__main__":
    unittest.main()
