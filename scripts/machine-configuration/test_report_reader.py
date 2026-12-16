"""Feed real local-agent Reasons through the app reader; ARM envelopes are synthetic."""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from machine_configuration import NAME, observation  # noqa: E402


def verify(directory):
    machine = ("/subscriptions/00000000-0000-4000-8000-000000000001/resourceGroups/"
               "synthetic-package-test/providers/Microsoft.HybridCompute/machines/synthetic-host")
    name = NAME + "$pidik33pnud5dqp6"
    assignment_id = machine + "/providers/Microsoft.GuestConfiguration/guestConfigurationAssignments/" + name
    expected = {
        "absent-in-scope": "not-found-in-scope",
        "missing-dependency": "dependencies-not-qualified",
        "multiple-approved-versions": "present",
        "version-not-qualified": "version-not-qualified",
        "invalid-manifest": "failed-assessment",
        "directory-bound": "failed-assessment",
    }
    qualification = json.loads((directory / "qualification.json").read_text(encoding="utf-8-sig"))
    if qualification.get("guestValidation") != "passed" or len(qualification.get("scenarios", [])) != len(expected):
        raise ValueError("A successful real-agent qualification is required.")
    results = []
    for scenario, state in expected.items():
        local = json.loads((directory / f"{scenario}.json").read_text(encoding="utf-8-sig"))
        if type(local.get("complianceStatus")) is not bool:
            raise ValueError("Unexpected local-agent compliance shape.")
        compliance = "Compliant" if local["complianceStatus"] else "NonCompliant"
        report_id = assignment_id + "/reports/33333333-3333-4333-8333-333333333333"
        assignment = {"name": name, "id": assignment_id, "properties": {
            "guestConfiguration": {"name": NAME, "assignmentType": "Audit",
                                   "contentHash": qualification["sha256"]},
            "provisioningState": "Succeeded", "complianceStatus": compliance, "latestReportId": report_id}}
        report = {"id": report_id, "properties": {
            "assignment": {"name": name, "configuration": {"name": NAME}}, "vm": {"id": machine},
            "endTime": local["endTime"], "complianceStatus": compliance,
            "details": {"complianceStatus": compliance, "resources": local["resources"]}}}
        reads, errors = [], []

        def read(path):
            reads.append(path)
            if path != report_id + "?api-version=2024-04-05":
                raise ValueError("Unexpected read outside the synthetic assignment.")
            return report

        result = observation(machine, [assignment], {"status": "Connected"}, read, errors,
                             datetime.fromisoformat(local["endTime"].replace("Z", "+00:00")))
        if result["state"] != state or errors or len(reads) != 1:
            raise AssertionError(f"{scenario}: expected {state}, got {result['state']}; {errors}")
        results.append({"scenario": scenario, "state": state, "passed": True})
    return {"armEnvelopes": "synthetic; not a live Azure report round-trip",
            "reasons": "unmodified real local-agent responses with synthetic module metadata",
            "scenarios": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.directory), indent=2))
