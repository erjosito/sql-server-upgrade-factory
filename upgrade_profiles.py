"""Implemented native target builds; selection is not compatibility approval."""
from factory import GateError

DEFAULT_TARGET_BUILD = "16.0.4325.4"
UPGRADE_TARGETS = (
    {"id": "sql2022-developer-rtm", "targetBuild": "16.0.1000.6",
     "label": "SQL Server 2022 Developer RTM", "requiresPatch": False,
     "warning": "Unpatched RTM is an isolated-test target, not a production servicing recommendation."},
    {"id": "sql2022-developer-pinned", "targetBuild": DEFAULT_TARGET_BUILD,
     "label": "SQL Server 2022 Developer CU28", "requiresPatch": True,
     "warning": ""},
)


def target_profile(build):
    if isinstance(build, str):
        for profile in UPGRADE_TARGETS:
            if profile["targetBuild"] == build:
                return dict(profile)
    raise GateError("Unsupported target build. Choose an implemented target from the target catalog; "
                    "arbitrary builds, media URLs and other major-version executors are not implemented.")


def target_catalog():
    return [dict(profile) for profile in UPGRADE_TARGETS]
