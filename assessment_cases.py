"""Opt-in import of one digest-pinned synthetic, non-executable example."""
import hashlib
import json
import logging
from pathlib import Path

from factory import now

CASE_KIND = "read-only-assessment-case"
CASE_ID = "synthetic-blocked-assessment"
ARTIFACT_SHA256 = "ad8dd89ed8bd80f0acd237ef6e1e67458fb95c195d80b9a1c026c483a3f356d9"
ARTIFACT = Path(__file__).parent / "data" / "assessment-cases" / "synthetic-blocked-assessment.json"


def assessment_case():
    original = ARTIFACT.read_bytes()
    if hashlib.sha256(original).hexdigest() != ARTIFACT_SHA256:
        raise RuntimeError("Bundled assessment artifact digest mismatch; no case was imported.")
    artifact = json.loads(original)
    return {
        "id": CASE_ID, "kind": CASE_KIND, "created": now(), "synthetic": True,
        "source": artifact["source"], "instanceName": artifact["instance"],
        "targets": [{"server": artifact["source"], "instance": artifact["instance"]}],
        "targetBuild": artifact["targetBuild"], "analysis": {},
        "scope": "SYNTHETIC example only; not real readiness evidence. No hosted execution.",
        "previewSnapshot": {
            "source": ARTIFACT.name, "retrievedAt": artifact["retrieval"]["observedAt"],
            "notice": "SYNTHETIC EXAMPLE, not genuine evidence or live controller state. "
                      "No guest collection occurred. Non-executable."
        },
        "assessmentCase": {
            "artifact": ARTIFACT.name, "artifactSha256": ARTIFACT_SHA256, "importedAt": now(),
            "capturedAt": artifact["capturedAt"], "verifiedAt": artifact["verifiedAt"],
            "collector": artifact["collector"], "sourceResourceId": artifact["sourceResourceId"],
            "evaluation": artifact["evaluation"], "policyRevision": artifact["policyRevision"],
            "policySha256": artifact["policySha256"], "rawFactsSha256": artifact["rawFactsSha256"],
            "rawFactsBytes": artifact["rawFactsBytes"], "collectorProvenance": artifact["collectorProvenance"],
            "retrieval": artifact["retrieval"], "counts": artifact["counts"],
            "limitation": artifact["limitation"]
        },
        "stages": {"assess": {
            "status": artifact["status"], "finished": artifact["verifiedAt"],
            "checks": artifact["checks"], "details": artifact["details"]
        }}
    }


def seed_assessment_case(store, *, allow_uncertain=False):
    case = assessment_case()
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT data FROM runs WHERE id=?", (CASE_ID,)).fetchone()
        if existing:
            retained = json.loads(existing["data"])
            if (retained.get("kind") != CASE_KIND or retained.get("source") != case["source"]
                    or retained.get("assessmentCase", {}).get("artifactSha256") != ARTIFACT_SHA256):
                raise RuntimeError("Bundled assessment case ID conflicts with existing evidence; nothing was overwritten.")
            return False
        if db.execute("SELECT 1 FROM jobs WHERE status='running' OR (status='uncertain' AND ?=0) LIMIT 1",
                      (int(bool(allow_uncertain)),)).fetchone():
            logging.warning("Bundled read-only assessment import deferred: native work is running or uncertain.")
            return False
        db.execute("INSERT INTO runs(id,created,data) VALUES(?,?,?)",
                   (CASE_ID, case["created"], json.dumps(case)))
    return True
