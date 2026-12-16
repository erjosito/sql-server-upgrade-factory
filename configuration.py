"""Customer-owned Azure scope. No deployment identity or execution is implied."""
import os
import re
from dataclasses import dataclass
from uuid import UUID


class ConfigurationError(ValueError):
    pass


def flag(name, environment=None):
    value = (os.environ if environment is None else environment).get(name, "false")
    if value not in ("true", "false"):
        raise ConfigurationError(f"{name} must be exactly true or false.")
    return value == "true"


def foundry_endpoint(endpoint):
    if not isinstance(endpoint, str) or not re.fullmatch(
            r"https://[a-z0-9][a-z0-9-]*\.services\.ai\.azure\.com/api/projects/[A-Za-z0-9_-]+", endpoint):
        raise ConfigurationError("A public-Azure Foundry project HTTPS endpoint is required, without query or fragment.")
    return endpoint


def validate_registration(record):
    if not isinstance(record, dict):
        raise ConfigurationError("Foundry registration must be an object.")
    foundry_endpoint(record.get("projectEndpoint"))
    for field in ("agentName", "agentVersion"):
        if not isinstance(record.get(field), str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", record[field]):
            raise ConfigurationError(f"Foundry registration requires a valid {field}.")
    if not re.fullmatch(r"[a-f0-9]{64}", str(record.get("knowledgeSha256") or "")):
        raise ConfigurationError("Foundry registration requires a real corpus SHA256.")


@dataclass(frozen=True)
class Configuration:
    subscription: str
    arc_group: str
    source: str
    compute_group: str
    owner: str
    location: str
    storage: str
    management_group: str
    executor_subscription: str

    @classmethod
    def load(cls, environment=None, *, require_executor=False):
        env = os.environ if environment is None else environment
        for name in ("FACTORY_EXECUTION_ENABLED", "FACTORY_LAB_ENABLED", "FACTORY_EXAMPLES_ENABLED"):
            flag(name, env)
        management_group = env.get("FACTORY_MANAGEMENT_GROUP_ID", "")
        subscription = env.get("AZURE_SUBSCRIPTION_ID", "")
        if bool(management_group) == bool(subscription):
            raise ConfigurationError("Configure exactly one discovery scope: AZURE_SUBSCRIPTION_ID or FACTORY_MANAGEMENT_GROUP_ID.")
        if management_group and not re.fullmatch(r"[A-Za-z0-9_().-]{1,90}", management_group):
            raise ConfigurationError("FACTORY_MANAGEMENT_GROUP_ID must be a management-group ID, not an ARM path.")
        executor_subscription = env.get("FACTORY_EXECUTOR_SUBSCRIPTION_ID", "") or subscription
        fields = (
            ("AZURE_SUBSCRIPTION_ID", r"[a-fA-F0-9-]{36}"),
            ("FACTORY_ARC_RESOURCE_GROUP", r"[A-Za-z0-9_().-]{1,90}"),
            ("FACTORY_SOURCE_HOST", r"[A-Za-z0-9][A-Za-z0-9-]{0,14}"),
            ("FACTORY_COMPUTE_RESOURCE_GROUP", r"[A-Za-z0-9_().-]{1,90}"),
            ("FACTORY_OWNER_ID", r"[a-fA-F0-9-]{36}"),
            ("FACTORY_LOCATION", r"[a-z0-9]{2,40}"),
            ("FACTORY_STORAGE_ACCOUNT", r"[a-z0-9]{3,24}"),
        )
        values = []
        for name, pattern in fields:
            value = env.get(name, "")
            optional_scope = name == "AZURE_SUBSCRIPTION_ID" and management_group
            optional_group = name == "FACTORY_ARC_RESOURCE_GROUP" and not require_executor
            if name == "FACTORY_STORAGE_ACCOUNT" and flag("FACTORY_EXECUTION_ENABLED", env) and not value:
                raise ConfigurationError("FACTORY_STORAGE_ACCOUNT is required for native execution evidence and locks.")
            legacy_optional = name in ("FACTORY_COMPUTE_RESOURCE_GROUP", "FACTORY_OWNER_ID", "FACTORY_LOCATION")
            if not value and (legacy_optional or optional_scope or optional_group or (name != "AZURE_SUBSCRIPTION_ID" and not require_executor)):
                values.append("")
                continue
            if not re.fullmatch(pattern, value) or value.endswith("."):
                raise ConfigurationError(f"{name} is required and must be a valid Azure scope value.")
            if name in ("AZURE_SUBSCRIPTION_ID", "FACTORY_OWNER_ID"):
                try:
                    if not UUID(value).int or str(UUID(value)).lower() != value.lower():
                        raise ValueError
                except ValueError as error:
                    raise ConfigurationError(f"{name} must be a nonzero UUID.") from error
            values.append(value)
        if executor_subscription:
            try:
                if str(UUID(executor_subscription)).lower() != executor_subscription.lower() or not UUID(executor_subscription).int:
                    raise ValueError
            except ValueError as error:
                raise ConfigurationError("FACTORY_EXECUTOR_SUBSCRIPTION_ID must be a nonzero UUID.") from error
        elif require_executor:
            raise ConfigurationError("Management-group discovery requires FACTORY_EXECUTOR_SUBSCRIPTION_ID for native work.")
        return cls(*values, management_group, executor_subscription)


# Loaded once per process, as are the existing executor's fixed paths.
SUBSCRIPTION = os.getenv("FACTORY_EXECUTOR_SUBSCRIPTION_ID") or os.getenv("AZURE_SUBSCRIPTION_ID", "")
GROUP = os.getenv("FACTORY_ARC_RESOURCE_GROUP", "")
SOURCE = os.getenv("FACTORY_SOURCE_HOST", "")
RG = os.getenv("FACTORY_COMPUTE_RESOURCE_GROUP", "")
OWNER = os.getenv("FACTORY_OWNER_ID", "")
LOCATION = os.getenv("FACTORY_LOCATION", "")


def render_guest(script, run_id, operation=None, target=None, target_build=None):
    from upgrade_profiles import DEFAULT_TARGET_BUILD, target_profile
    profile = target_profile(DEFAULT_TARGET_BUILD if target_build is None else target_build)
    if run_id and not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise ConfigurationError("Guest run identity must be a fixed 32-character hexadecimal ID.")
    if operation is not None and not re.fullmatch(r"[a-z-]+", operation):
        raise ConfigurationError("Guest operation must be a fixed operation name.")
    config = Configuration.load(require_executor=target is None)
    if target is not None:
        from targets import assignment, TARGET_KIND
        assignment({"kind": TARGET_KIND, "targets": [target], "source": target.get("server")})
    substitutions = {
        "__SOURCE_HOST__": config.source, "__OWNER_ID__": config.owner,
        "__STORAGE_ACCOUNT__": config.storage, "__RUN_ID__": run_id,
        "__SELECTED_TARGET__": "true" if target else "false",
        "__TARGET_BUILD__": profile["targetBuild"],
        "__TARGET_REQUIRES_PATCH__": "true" if profile["requiresPatch"] else "false",
        "__MACHINE_RESOURCE_ID__": target["serverResourceId"].replace("'", "''") if target else "",
        "__ENGINE_RESOURCE_ID__": target["resourceId"].replace("'", "''") if target else "",
    }
    if target:
        substitutions["__SOURCE_HOST__"] = target["server"]
    if operation is not None:
        substitutions["__OPERATION__"] = operation
    for marker, value in substitutions.items():
        script = script.replace(marker, value)
    if re.search(r"__[A-Z_]+__", script):
        raise ConfigurationError("Guest script contains unresolved configuration markers.")
    return script
