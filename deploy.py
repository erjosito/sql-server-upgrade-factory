"""Package or deploy the controller to an existing customer-owned Linux Web App."""
import argparse
import hashlib
import json
import os
import subprocess
import tempfile
import zipfile
from pathlib import Path

from configuration import Configuration, ConfigurationError, validate_registration

ROOT = Path(__file__).parent
RUNTIME_FILES = (
    "app.py", "configuration.py", "discovery.py", "planning.py", "targets.py", "upgrade_profiles.py", "execution_audit.py", "query_comparison.py", "factory.py", "engine_factory.py",
    "assessment_cases.py", "assessment_intake.py", "bpa.py", "connectivity.py",
    "diagnostics.py", "component_coverage.py", "regression.py", "application_validation.py", "knowledge_base.py", "monitoring.py",
    "azure_reads.py", "arc_features.py", "machine_configuration.py", "dbatools_assessment.py", "requirements.txt", "startup.sh", "LICENSE",
)
GUEST_FILES = ("instance-stage.ps1", "postmortem.ps1", "telemetry-evidence.ps1", "component-evidence.ps1", "dbatools-assessment.ps1", "dbatools-install.ps1")
EXAMPLE_FILES = tuple(Path("examples") / "orders" / name for name in ("app.py", "README.md", "requirements.txt"))
SETTING_NAMES = {
    "AZURE_SUBSCRIPTION_ID", "FACTORY_ARC_RESOURCE_GROUP", "FACTORY_SOURCE_HOST",
    "FACTORY_STORAGE_ACCOUNT",
    "FACTORY_MANAGEMENT_GROUP_ID", "FACTORY_EXECUTOR_SUBSCRIPTION_ID",
}


def az(*args):
    command = ["az.cmd" if os.name == "nt" else "az", *args, "--only-show-errors", "-o", "json"]
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
    if result.returncode:
        # CLI failures can echo protected app settings or request payloads.
        raise RuntimeError(f"Azure CLI {args[0]} {args[1]} failed (exit {result.returncode}); inspect privately.")
    return json.loads(result.stdout) if result.stdout.strip() else None


def customer_settings(path):
    settings = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(settings, dict) or set(settings) - SETTING_NAMES:
        raise ConfigurationError("Settings may contain only the non-secret keys in customer-settings.example.json.")
    Configuration.load(settings)
    return {**settings, "FACTORY_EXECUTION_ENABLED": "false", "FACTORY_LAB_ENABLED": "false",
            "FACTORY_EXAMPLES_ENABLED": "false", "FACTORY_STATE_DIR": "/home/factory-state"}


def package(destination, root=ROOT, require_expert=False):
    root = root.resolve()
    files = [root / name for name in RUNTIME_FILES]
    files += [root / "scripts" / name for name in GUEST_FILES]
    files.append(root / "docs" / "machine-configuration-dbatools.md")
    files += [root / name for name in EXAMPLE_FILES]
    for folder, suffix in (("templates", ".html"), ("static", ".js"), ("static", ".css"), ("static", ".svg"),
                           ("knowledge", ".md")):
        files += sorted(p for p in (root / folder).glob("*" + suffix) if not p.name.endswith(".test.js"))
    files += [root / "agents" / "sql-upgrade-expert.md",
              root / "data" / "assessment-cases" / "synthetic-blocked-assessment.json"]
    registration = root / "agents" / "deployment.json"
    if require_expert and not registration.exists():
        raise ConfigurationError("Setup prerequisite: register the reviewed corpus in your Foundry project.")
    if registration.exists():
        from factory import knowledge_pack
        record = json.loads(registration.read_text(encoding="utf-8"))
        digest = hashlib.sha256(knowledge_pack(root / "knowledge")["corpus"].encode()).hexdigest()
        if record.get("knowledgeSha256") != digest:
            raise ConfigurationError("Foundry registration is stale. Register the reviewed corpus before packaging.")
        validate_registration(record)
        files.append(registration)
    if Path(destination).resolve() in (p.resolve() for p in files):
        raise ConfigurationError("Package destination must not overwrite a source file.")
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            if path.is_symlink() or root not in path.resolve().parents:
                raise ConfigurationError("Deployment files must be regular files inside the source root.")
            archive.write(path, path.relative_to(root).as_posix())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--settings-file", required=True)
    parser.add_argument("--package", required=True, help="Output zip; packaging alone makes no Azure calls")
    parser.add_argument("--apply", action="store_true", help="Explicitly deploy to an existing Web App")
    parser.add_argument("--require-expert", action="store_true", help="Fail packaging if registration is missing")
    parser.add_argument("--controller-resource-group")
    parser.add_argument("--app-name")
    args = parser.parse_args()
    settings = customer_settings(args.settings_file)
    if args.apply and (not args.controller_resource_group or not args.app_name):
        parser.error("--apply requires --controller-resource-group and --app-name")
    if args.apply:
        for name in ("FACTORY_PASSWORD", "FACTORY_SESSION_SECRET"):
            value = os.getenv(name, "")
            if len(value) < 32:
                raise ConfigurationError(f"Set {name} to a strong secret (32+ characters) or a Key Vault reference.")
            settings[name] = value
    package(args.package, require_expert=args.require_expert)
    if not args.apply:
        print("Controller package created. No Azure operations performed; deployment defaults to execution disabled.")
        return
    subscription = os.getenv("FACTORY_CONTROLLER_SUBSCRIPTION_ID") or settings.get("AZURE_SUBSCRIPTION_ID")
    if not subscription:
        raise ConfigurationError("Management-group discovery requires FACTORY_CONTROLLER_SUBSCRIPTION_ID for deployment.")
    from uuid import UUID
    if not UUID(subscription).int:
        raise ConfigurationError("FACTORY_CONTROLLER_SUBSCRIPTION_ID must be a nonzero UUID.")
    scope = ["--subscription", subscription,
             "-g", args.controller_resource_group, "-n", args.app_name]
    app = az("webapp", "show", *scope)
    if not app.get("reserved") or not app.get("identity", {}).get("principalId"):
        raise ConfigurationError("An existing Linux Web App with system-assigned managed identity is required.")
    settings.update(SCM_DO_BUILD_DURING_DEPLOYMENT="true", WEBSITES_CONTAINER_START_TIME_LIMIT="600")
    unset = sorted(SETTING_NAMES - settings.keys())
    if unset:
        az("webapp", "config", "appsettings", "delete", *scope, "--setting-names", *unset)
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "settings.json"
        path.write_text(json.dumps(settings), encoding="utf-8")
        az("webapp", "config", "appsettings", "set", *scope, "--settings", "@" + str(path))
    az("webapp", "config", "set", *scope, "--startup-file", "bash startup.sh")
    az("webapp", "update", *scope, "--https-only", "true")
    az("webapp", "deploy", *scope, "--src-path", str(Path(args.package).resolve()), "--type", "zip",
       "--async", "true", "--track-status", "false", "--timeout", "900000")
    print("Deployment submitted with execution disabled. Existing ingress and role assignments were not changed.")
    if not (ROOT / "agents" / "deployment.json").exists():
        print("Expert unavailable until the reviewed corpus is registered in your Foundry project.")


if __name__ == "__main__":
    main()
