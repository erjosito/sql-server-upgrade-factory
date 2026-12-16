import hmac
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from collections import deque
from pathlib import Path

from flask import Flask, Response, jsonify, render_template, request, session
from werkzeug.exceptions import HTTPException

from engine_factory import ARC_PATH, SUBSCRIPTION, Azure, Factory, GateError, KIND, SOURCE, STAGES, Store, TARGET_BUILD
from factory import knowledge_pack, now
from bpa import register_bpa
from assessment_intake import register_upgrade_assessment
from assessment_cases import seed_assessment_case
from query_comparison import compare_query_store
from regression import register_regression
from application_validation import register_application_tests
from connectivity import register_connectivity
from diagnostics import register_diagnostics
from configuration import Configuration, flag
from planning import PLANNING_KIND
from targets import TARGET_KIND
from discovery import discovery_scope
from component_coverage import register_components, validation_resolved
from knowledge_base import register_knowledge
from monitoring import register_monitoring
from arc_features import ArcFeatures
from upgrade_profiles import target_catalog, target_profile
from execution_audit import upgrade_resolved
from dbatools_assessment import register_dbatools


def create_app(store=None, azure=None):
    if azure is None:
        Configuration.load()
    app = Flask(__name__)
    app.secret_key = os.getenv("FACTORY_SESSION_SECRET") or secrets.token_hex(32)
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
                      SESSION_COOKIE_SECURE=bool(os.getenv("WEBSITE_SITE_NAME")),
                      MAX_CONTENT_LENGTH=16 * 1024)
    password = os.getenv("FACTORY_PASSWORD")
    failures = deque()
    auth_lock = threading.Lock()
    if os.getenv("WEBSITE_SITE_NAME") and not password:
        raise RuntimeError("Cloud deployment requires FACTORY_PASSWORD.")
    if os.getenv("WEBSITE_SITE_NAME") and not os.getenv("FACTORY_SESSION_SECRET"):
        raise RuntimeError("Cloud deployment requires a persistent FACTORY_SESSION_SECRET.")
    if os.getenv("WEBSITE_SITE_NAME"):
        for name in ("FACTORY_PASSWORD", "FACTORY_SESSION_SECRET"):
            if len(os.environ[name]) < 32 or os.environ[name].startswith("@Microsoft.KeyVault("):
                raise RuntimeError(f"{name} requires a resolved strong secret (32+ characters).")
    state = Path(os.getenv("FACTORY_STATE_DIR", str(Path(__file__).parent / "state")))
    store = store or Store(state / "factory.db")
    execution_enabled = flag("FACTORY_EXECUTION_ENABLED")
    if flag("FACTORY_EXAMPLES_ENABLED"):
        seed_assessment_case(store, allow_uncertain=not execution_enabled)
    factory = Factory(store, azure or Azure())
    app.extensions["factory"] = factory
    register_dbatools(app, factory)
    register_bpa(app, store, factory.azure)
    register_upgrade_assessment(app, store)
    register_connectivity(app, store, factory.azure)
    register_diagnostics(app, store, factory.azure)
    register_components(app, factory.components)
    register_regression(app, store)
    register_application_tests(app, factory.application_tests)
    register_knowledge(app, factory.azure)
    register_monitoring(app, factory.monitoring)

    @app.before_request
    def authorize():
        if request.path == "/health":
            return None
        if password:
            with auth_lock:
                cutoff = time.monotonic() - 60
                while failures and failures[0] <= cutoff:
                    failures.popleft()
                if len(failures) >= 10:
                    return jsonify(error="Too many authentication failures. Wait one minute."), 429, {"Retry-After": "60"}
                auth = request.authorization
                if not auth or auth.username != "operator" or not hmac.compare_digest(
                        (auth.password or "").encode("utf-8"), password.encode("utf-8")):
                    failures.append(time.monotonic())
                    return jsonify(error="Operator authentication required."), 401, {
                        "WWW-Authenticate": 'Basic realm="SQL Upgrade Factory"'}
        elif request.host.split(":")[0] not in ("127.0.0.1", "localhost"):
            return jsonify(error="Unauthenticated mode is loopback-only."), 403
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            expected = session.get("csrf")
            actual = request.headers.get("X-CSRF-Token", "")
            if not expected or not hmac.compare_digest(expected.encode("utf-8"), actual.encode("utf-8")):
                return jsonify(error="Invalid CSRF token. Reload the dashboard."), 403

    @app.after_request
    def security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        if os.getenv("WEBSITE_SITE_NAME"):
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self'; script-src 'self'; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        return response

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/")
    def index():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return render_template("preview.html")

    @app.get("/knowledge/<document_id>")
    def knowledge(document_id):
        pack = knowledge_pack()
        if document_id not in pack["contents"]:
            return jsonify(error="Unknown knowledge document."), 404
        return Response(pack["contents"][document_id], content_type="text/plain; charset=utf-8")

    @app.get("/api/discovery")
    def discovery():
        return jsonify(ArcFeatures(factory.azure).inventory(factory.azure.discover()))

    @app.get("/help/machine-configuration-dbatools")
    def machine_configuration_help():
        path = Path(__file__).parent / "docs" / "machine-configuration-dbatools.md"
        return Response(path.read_text(encoding="utf-8"), content_type="text/plain; charset=utf-8")

    @app.get("/api/config")
    def configuration():
        return jsonify(executionEnabled=execution_enabled, source=SOURCE, stages=STAGES, targetBuild=TARGET_BUILD,
                       upgradeTargets=target_catalog(),
                       discoveryScope=discovery_scope(),
                       executorMachineResourceId=f"/subscriptions/{SUBSCRIPTION}{ARC_PATH}" if SOURCE else None,
                       knowledgeDocuments=knowledge_pack()["documents"])

    @app.get("/api/runs")
    def runs():
        include_archived = request.args.get("includeArchived", "false").lower() == "true"
        return jsonify([run for run in store.list() if include_archived or not run.get("archived")])

    @app.get("/api/wave-plans")
    def wave_plans():
        return jsonify(plans=store.wave_plans())

    @app.post("/api/wave-plans")
    def create_wave_plan():
        request.max_content_length = 256 * 1024
        body = request.get_json()
        if not isinstance(body, dict) or set(body) != {"name", "targetBuild", "waves"}:
            raise GateError("Supply name, targetBuild and waves in a JSON object.")
        def valid_name(value):
            return isinstance(value, str) and 1 <= len(value.strip()) <= 80
        if not valid_name(body["name"]):
            raise GateError("A plan name of 1 to 80 characters is required.")
        profile = target_profile(body["targetBuild"])
        waves = body["waves"]
        if not isinstance(waves, list) or not 1 <= len(waves) <= 20:
            raise GateError("A planning-only plan requires 1 to 20 named waves.")
        seen, names = set(), set()
        for wave in waves:
            if not isinstance(wave, dict) or set(wave) != {"name", "resourceIds"} or not valid_name(wave["name"]):
                raise GateError("Each wave requires a name and resourceIds.")
            name = wave["name"].strip().casefold()
            if name in names:
                raise GateError("Wave names must be distinct.")
            names.add(name)
            ids = wave["resourceIds"]
            if not isinstance(ids, list) or not 1 <= len(ids) <= 400:
                raise GateError("Each wave requires 1 to 400 actual Engine resource IDs.")
            for resource_id in ids:
                if not isinstance(resource_id, str) or not 1 <= len(resource_id) <= 2048:
                    raise GateError("Each resource ID must be a nonempty string of at most 2048 characters.")
                key = resource_id.casefold()
                if key in seen:
                    raise GateError("An Engine resource may appear only once in a plan.")
                seen.add(key)
        if len(seen) > 400:
            raise GateError("A plan supports at most 400 Engine targets.")
        inventory = factory.azure.discover()
        engines = {item["id"].casefold(): item for item in inventory["instances"]}
        resolved = []
        target_major = int(profile["targetBuild"].split(".")[0])
        for wave in waves:
            targets = []
            for resource_id in wave["resourceIds"]:
                item = engines.get(resource_id.casefold())
                if item is None:
                    raise GateError("A selected Engine resource is not present in the fresh Azure inventory.")
                for field in ("reportedVersion", "reportedPatch", "version"):
                    value = str(item.get(field) or "")
                    build = re.match(r"^\s*(\d{1,2})(?:\.|$)", value)
                    exact_build = re.fullmatch(r"\s*(\d{1,2}\.\d+\.\d+\.\d+)\s*", value)
                    if exact_build and tuple(map(int, exact_build.group(1).split("."))) > tuple(map(int, profile["targetBuild"].split("."))):
                        raise GateError("Downgrade planning is not supported: a selected source build is newer than the target.")
                    year = re.search(r"\b(2012|2014|2016|2017|2019|2022|2025)\b", value)
                    major = int(build.group(1)) if build else (
                        {"2012": 11, "2014": 12, "2016": 13, "2017": 14, "2019": 15,
                         "2022": 16, "2025": 17}.get(year.group(1)) if year else None)
                    if major is not None and major > target_major:
                        raise GateError("Downgrade planning is not supported: a selected source is newer than the target.")
                targets.append(item)
            resolved.append({"name": wave["name"].strip(), "targets": targets})
        plan = {"id": uuid.uuid4().hex, "name": body["name"].strip(), "targetBuild": profile["targetBuild"],
                "waves": resolved, "status": "planning-only", "createdAt": now(),
                "inventoryCollectedAt": inventory["collectedAt"]}
        store.save_wave_plan(plan)
        return jsonify(plan), 201

    @app.post("/api/runs")
    def create_run():
        body = request.get_json() if request.get_data() else {}
        if isinstance(body, dict) and "resourceIds" in body:
            if set(body) - {"resourceIds", "targetBuild"}:
                raise GateError("Supply selected resourceIds and an implemented targetBuild only.")
            profile = target_profile(body.get("targetBuild", TARGET_BUILD))
            created = store.create_targets(factory.azure.discover(), body["resourceIds"], profile["targetBuild"])
            return jsonify(created[0] if len(created) == 1 else {
                "kind": "instance-upgrade-batch-v1", "id": created[0]["id"], "runs": created}), 201
        if not isinstance(body, dict) or set(body) - {"targets", "targetBuild"}:
            raise GateError("Supply only optional targets and targetBuild in a JSON object.")
        profile = target_profile(body.get("targetBuild", TARGET_BUILD))
        if "targets" in body and body["targets"] != [{"server": SOURCE, "instance": "MSSQLSERVER"}]:
            raise GateError("Demo restriction: execution supports only the configured single pilot "
                            f"{SOURCE}/MSSQLSERVER; use resourceIds for inventory-selected Engines.")
        return jsonify(store.create(profile["targetBuild"])), 201

    @app.get("/api/runs/<run_id>")
    def run(run_id):
        recorded = store.get(run_id)
        components = factory.components.for_run(recorded)
        return jsonify({**recorded, "jobs": store.jobs(run_id),
                        "queryLatencyComparison": compare_query_store(recorded),
                        "databaseRegression": app.extensions["regression"].get(run_id),
                        "applicationTestDesign": factory.application_tests.get(run_id),
                        "componentCoverage": components,
                        "executionAudit": factory.execution_audit.view(recorded),
                        "dbatoolsAssessment": app.extensions["dbatools_assessment"].get(run_id),
                        "upgradeContinuationResolved": upgrade_resolved(recorded),
                        "componentValidationResolved": validation_resolved(recorded, components)})

    @app.get("/api/runs/<run_id>/plan-options")
    def plan_options(run_id):
        recorded = store.get(run_id)
        native_eligible = recorded.get("kind") == TARGET_KIND
        assessment = recorded.get("stages", {}).get("assess", {})
        custom = assessment.get("status", "missing") if assessment.get("checks") else "missing"
        eligibility = {"customAssessment": custom, "nativeSetupRules": "unknown",
                       "ssmsUpgradeAssessment": "unknown", "targetSpecificAssessment":
                       "recorded-configured-target" if assessment.get("checks") and recorded.get("targetBuild") in
                       [item["targetBuild"] for item in target_catalog()] else "required"}
        candidates = [{**profile, "executionAvailable": native_eligible,
            "eligibility": (eligibility if recorded.get("targetBuild") == profile["targetBuild"] else
                            {**eligibility, "customAssessment": "missing", "targetSpecificAssessment": "required"}),
            "requirements": ["Execution requires an inventory-assigned standalone SQL 2019 Developer default instance; legacy pilots are historical.",
                             "Custom Assess results apply only to the recorded configured target.",
                             "Native Setup rules and complete upgrade assessment remain unverified.",
                             "Recovery, prerequisites, explicit approval and all execution gates still apply."],
            "knowledgeIds": ["PATH-2022", "READINESS-RECOVERY"]} for profile in target_catalog()]
        available_ids = {document["id"] for document in knowledge_pack()["documents"]}
        reference_ids = ["FACTS-SUPPORTED-PATHS-2022", "FACTS-HOST-REQUIREMENTS-2022"]
        if set(reference_ids).issubset(available_ids):
            candidates.append({
                "id": "sql2025-reference", "label": "SQL Server 2025 family (conditional reference only)",
                "executionAvailable": False,
                "eligibility": {**eligibility, "customAssessment": "missing", "targetSpecificAssessment": "required"},
                "requirements": ["Requires a new SQL Server 2025-specific source, feature, edition and host assessment.",
                                 "No exact build or edition mapping has been validated by this prototype.",
                                 "Current SQL Server 2022 custom checks do not establish SQL Server 2025 eligibility.",
                                 "Reference only; this prototype cannot select or execute this target."],
                "knowledgeIds": reference_ids})
        selected = next((item["id"] for item in candidates if item.get("targetBuild") == recorded.get("targetBuild")), None)
        return jsonify(selectedCandidateId=selected, candidates=candidates,
                       notice="Implemented targets are selectable when creating a new run, not compatibility certification. "
                              "executionAvailable describes implemented capability only, not readiness or permission. "
                              "The recorded target is immutable; no assessment or execution is performed here.")

    @app.delete("/api/runs/<run_id>")
    def delete_run(run_id):
        if factory.components.get(run_id)["reviewHistoryCount"]:
            raise GateError("This run retains component owner evidence and is not an empty draft.")
        if app.extensions["upgrade_assessment"].read(run_id)["uploads"]:
            raise GateError("This run retains uploaded assessment evidence and is not an empty draft.")
        try:
            store.delete_draft(run_id)
        except sqlite3.IntegrityError as error:
            if str(error) not in ("Run retains uploaded assessment evidence", "Run retains component owner evidence"):
                if str(error) == "Run retains regression evidence":
                    raise GateError("This run retains regression evidence and cannot be deleted. Archive it instead.") from error
                if str(error) == "Run retains application test records":
                    raise GateError("This run retains application test records. Archive it instead.") from error
                raise
            if str(error) == "Run retains component owner evidence":
                raise GateError("This run retains component owner evidence and cannot be deleted.") from error
            raise GateError("This run retains uploaded assessment evidence and cannot be deleted.") from error
        return jsonify(deleted=run_id)

    @app.post("/api/runs/<run_id>/rename")
    def rename_run(run_id):
        body = request.get_json()
        if not isinstance(body, dict) or set(body) != {"displayName"}:
            raise GateError("Supply only displayName as a string.")
        return jsonify(store.rename(run_id, body["displayName"]))

    @app.post("/api/runs/<run_id>/archive")
    def archive_run(run_id):
        body = request.get_json()
        if not isinstance(body, dict) or set(body) != {"archived"} or not isinstance(body["archived"], bool):
            raise GateError("Supply only archived as an explicit boolean.")
        data = store.archive(run_id, body["archived"])
        return jsonify(**data, jobs=store.jobs(run_id))

    @app.post("/api/expert")
    def expert():
        body = request.get_json()
        if not isinstance(body, dict) or set(body) - {"question", "stage", "runId", "discoveryScope", "intent"}:
            raise GateError("Supply only question, stage, optional runId, discoveryScope and intent in a JSON object.")
        question, stage = body.get("question"), body.get("stage")
        if not isinstance(question, str) or not 1 <= len(question.strip()) <= 2000:
            raise GateError("Question must contain 1 to 2000 characters.")
        if not isinstance(stage, str) or stage not in STAGES:
            raise GateError("Select a valid stage.")
        intent = body.get("intent", "question")
        if not isinstance(intent, str) or intent not in ("question", "explain"):
            raise GateError("intent must be question or explain.")
        run_id = body.get("runId")
        if "runId" in body and (not isinstance(run_id, str) or not 1 <= len(run_id) <= 128):
            raise GateError("runId must be a nonempty string of at most 128 characters.")
        scope = body.get("discoveryScope", "run" if run_id is not None else "estate")
        if "discoveryScope" in body and stage != "discover":
            raise GateError("discoveryScope is only supported for Discover.")
        if not isinstance(scope, str) or scope not in ("run", "estate"):
            raise GateError("discoveryScope must be run or estate.")
        if run_id is None and scope == "run":
            raise GateError("Run-scoped Discover questions require a recorded run.")
        recorded = store.get(run_id) if run_id is not None else None
        if recorded is not None:
            recorded = {**recorded, "componentCoverage": factory.components.for_run(recorded)}
        bpa_context = app.extensions["bpa"].expert_context(run_id) if recorded is not None and stage in (
            "assess", "plan") else None
        return jsonify(factory.azure.ask_expert(question.strip(), stage, recorded, scope, TARGET_BUILD, intent,
                                               bpa_context=bpa_context))

    @app.post("/api/runs/<run_id>/actions/<action>")
    def execute(run_id, action):
        body = request.get_json()
        if not isinstance(body, dict):
            raise GateError("A JSON object is required.")
        if "approved" in body and not isinstance(body["approved"], bool):
            raise GateError("Approval must be an explicit boolean.")
        if store.get(run_id).get("kind") == PLANNING_KIND:
            raise GateError("Selected-resource records are assessment/planning only. Selection never authorizes guest execution.")
        if not execution_enabled:
            raise GateError("Execution is disabled on this dashboard. No native action was submitted.")
        if "previewSnapshot" in store.get(run_id):
            raise GateError("Imported preview snapshots cannot execute actions.")
        job = factory.submit(run_id, action, body.get("approved", False), body.get("stage"))
        return jsonify(job=job), 202

    @app.post("/api/runs/<run_id>/recovery-readiness")
    def recovery_readiness(run_id):
        return jsonify(store.approve_recovery(run_id, request.get_json()))

    @app.post("/api/runs/<run_id>/infrastructure-protection")
    def infrastructure_protection(run_id):
        return jsonify(store.record_protection(run_id, request.get_json()))

    @app.post("/api/runs/<run_id>/upgrade-continuation")
    def continue_upgrade(run_id):
        if not execution_enabled:
            raise GateError("Execution is disabled. No continuation was submitted.")
        return jsonify(job=factory.continue_upgrade(run_id, request.get_json())), 202

    @app.post("/api/runs/<run_id>/closeout")
    def closeout(run_id):
        return jsonify(factory.execution_audit.closeout(run_id, request.get_json())), 201

    @app.get("/api/runs/<run_id>/evidence")
    def evidence(run_id):
        recorded = store.get(run_id)
        response = jsonify({**recorded, "jobs": store.jobs(run_id),
            "executionEvents": factory.execution_audit.events(run_id, full=True),
            "executionInterventions": factory.execution_audit.interventions(run_id),
            "componentCoverage": factory.components.for_run(recorded),
            "databaseRegression": app.extensions["regression"].get(run_id),
            "applicationTestDesign": factory.application_tests.get(run_id),
            "assessmentIntake": app.extensions["upgrade_assessment"].read(run_id),
            "dbatoolsAssessment": app.extensions["dbatools_assessment"].get(run_id),
            "dbatoolsInstallation": app.extensions["dbatools_assessment"].get(run_id, "dbatools-install"),
            "evidenceExport": {"schemaVersion": 1, "exportedAt": now(),
                "scope": "Run, complete controller jobs and execution journal, interventions and current evidence sidecar views",
                "limitations": ["Not a controller-state backup or a complete sidecar database export",
                               "Original uploaded files and private Blob artifacts remain at their recorded locations",
                               "External evidence references and operator-declared closeout are not independently verified"]}})
        response.headers["Content-Disposition"] = f'attachment; filename="factory-{run_id}.json"'
        return response

    @app.errorhandler(GateError)
    def gate_error(error):
        return jsonify(error=str(error)), 409

    @app.errorhandler(Exception)
    def unexpected_error(error):
        if isinstance(error, HTTPException):
            return jsonify(error=error.description), error.code
        logging.exception("Request failed")
        return jsonify(error="Controller error. Inspect server logs; no success was recorded."), 500

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=int(os.getenv("PORT", "8088")), threaded=True)
