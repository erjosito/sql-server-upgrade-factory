import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app import create_app
from assessment_cases import ARTIFACT, ARTIFACT_SHA256, CASE_ID, seed_assessment_case
from assessment_intake import MAX_REPORT_BYTES, report_validation
from engine_factory import Store


def synthetic_ssms_report(source="fixture-host"):
    return {"Name": "Synthetic compatibility export", "SourcePlatform": "SqlOnPrem",
            "TargetPlatform": "SqlServerWindows2022", "Status": "Completed",
            "StartedOn": "2020-01-02T03:04:05.1234567+00:00", "EndedOn": "2020-01-02T03:05:00Z",
            "EvaluateCompatibilityIssues": True, "EvaluateFeatureRecommendations": False,
            "EvaluateFeatureParity": False, "DmaVersion": {},
            "Databases": [{"Name": "ActualDb", "ServerName": source, "ServerVersion": "15.0.4455.2",
                           "Status": "Completed", "AssessmentRecommendations": [], "SizeMB": 24.0,
                           "ServerEdition": "Developer Edition (64-bit)", "CompatibilityLevel": "CompatLevel150"}],
            "ServerInstances": [{"ServerName": "tcp:192.0.2.10", "Version": "15.0.4455.2",
                                 "Status": "Completed", "AssessmentRecommendations": []}]}


class AssessmentIntakeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "factory.db")
        self.azure = Mock()
        with patch.dict("os.environ", {"FACTORY_PASSWORD": "test-only", "WEBSITE_SITE_NAME": "",
                                       "FACTORY_EXECUTION_ENABLED": "false", "FACTORY_EXAMPLES_ENABLED": "true"}):
            self.app = create_app(self.store, self.azure)
        self.addCleanup(self.app.extensions["factory"].pool.shutdown)
        self.client = self.app.test_client()
        self.auth = ("operator", "test-only")
        self.client.get("/", auth=self.auth)
        with self.client.session_transaction() as session:
            self.headers = {"X-CSRF-Token": session["csrf"]}
        self.run = self.store.create()
        self.run["baseline"] = {"version": "15.0.4455.2", "databases": [{"name": "ActualDb"}]}
        self.store.save(self.run)
        target = self.run["targets"][0]
        self.scope = {"source": target["server"], "instance": target["instance"],
                      "sourceBuild": "15.0.4455.2", "targetBuild": self.run["targetBuild"],
                      "databases": ["ActualDb"]}
        self.url = f'/api/runs/{self.run["id"]}/upgrade-assessment'

    def post(self, content=b'{"unrecognized": true}', filename="assessment_sample.json", scope=None, **kwargs):
        with io.BytesIO(content) as stream:
            response = self.client.post(self.url, data={"report": (stream, filename),
                                        "scope": json.dumps(self.scope if scope is None else scope)},
                                        auth=self.auth, headers=self.headers, **kwargs)
        response.request.environ["wsgi.input"].close()
        self.addCleanup(response.close)
        return response

    def use_curated_case(self):
        self.run = self.store.get(CASE_ID)
        self.url = f"/api/runs/{CASE_ID}/upgrade-assessment"
        self.scope = {"source": self.run["source"], "instance": self.run["instanceName"],
                      "sourceBuild": "15.0.4455.2", "targetBuild": self.run["targetBuild"], "databases": []}

    def test_existing_original_is_interpreted_without_rewriting_upload_or_run(self):
        content = b"\xef\xbb\xbf" + json.dumps(synthetic_ssms_report(self.scope["source"]), indent=2).encode()
        before_run = self.store.get(self.run["id"])
        dto = self.post(content).json
        self.assertTrue(dto["validation"]["formatRecognized"])
        self.assertTrue(dto["validation"]["report"]["emptyCompatibilityResult"])
        self.assertFalse(dto["validation"]["scopeValidated"])
        self.assertEqual(dto["validation"]["report"]["provenance"]["originalSha256"],
                         hashlib.sha256(content).hexdigest())
        self.assertEqual(dto["validation"]["report"]["coverage"]["completedDatabases"], ["ActualDb"])
        with self.store.connect() as db:
            before = tuple(db.execute("SELECT metadata,original FROM upgrade_assessment_uploads WHERE id=?",
                                      (dto["id"],)).fetchone())
        self.assertNotIn("validation", json.loads(before[0]))
        for _ in range(2):
            listed = self.client.get(self.url, auth=self.auth).json["uploads"][0]
            self.assertTrue(listed["validation"]["formatRecognized"])
            self.assertFalse(listed["formatRecognized"], "Immutable original intake metadata remains unchanged")
            self.assertEqual(listed["operatorDeclaredScope"], self.scope)
        with self.store.connect() as db:
            self.assertEqual(tuple(db.execute("SELECT metadata,original FROM upgrade_assessment_uploads WHERE id=?",
                                             (dto["id"],)).fetchone()), before)
        self.assertEqual(self.store.get(self.run["id"]), before_run)
        self.assertEqual(self.azure.mock_calls, [])
        self.assertEqual(self.store.jobs(self.run["id"]), [])
        download = self.client.get(self.url + "/" + dto["id"] + "/download", auth=self.auth)
        self.assertEqual(download.data, content)

    def test_curated_report_empty_declaration_and_corrupt_original_remain_unassessed(self):
        self.use_curated_case()
        before = self.store.get(CASE_ID)
        dto = self.post(json.dumps(synthetic_ssms_report(self.scope["source"])).encode()).json
        view = dto["validation"]
        self.assertTrue(view["formatRecognized"])
        self.assertEqual(view["report"]["databases"][0]["name"], "ActualDb")
        self.assertTrue(any("No database coverage was declared" in issue for issue in view["issues"]))
        self.assertEqual(dto["operatorDeclaredScope"]["databases"], [])
        self.assertFalse(view["scopeValidated"])
        self.assertEqual(view["compatibilityStatus"], "Not assessed")
        self.assertEqual(self.store.get(CASE_ID), before)
        with self.store.connect() as db:
            db.execute("UPDATE upgrade_assessment_uploads SET original=? WHERE id=?", (b"tampered", dto["id"]))
        corrupt = self.client.get(self.url, auth=self.auth).json["uploads"][0]["validation"]
        self.assertEqual(corrupt["status"], "integrity-error")
        self.assertFalse(corrupt["formatRecognized"])
        self.assertIsNone(corrupt["report"])

    def test_curated_case_manual_sidecar_append_original_policy_unchanged_and_retained(self):
        self.use_curated_case()
        before = self.store.get(CASE_ID)
        content = b'{"testShapeOnly":"not a genuine report","targetMajor":2022,"findings":[]}'
        first = self.post(content)
        self.assertEqual(first.status_code, 201)
        self.assertEqual(first.json["recordedScopeAtUpload"]["sourceBuild"], "15.0.4455.2")
        self.assertEqual(first.json["operatorDeclaredScope"]["targetBuild"], "16.0.4325.4")
        self.assertFalse(first.json["scopeValidated"])
        self.assertFalse(first.json["formatRecognized"])
        self.assertEqual(first.json["compatibilityStatus"], "Not assessed")
        self.assertIn("specific CU/build", first.json["notice"])
        self.assertEqual(self.post(content).status_code, 201)
        self.assertEqual(len(self.client.get(self.url, auth=self.auth).json["uploads"]), 2)
        download_url = self.url + "/" + first.json["id"] + "/download"
        self.assertEqual(self.client.get(download_url).status_code, 401)
        self.assertEqual(self.client.get(download_url, auth=self.auth).data, content)
        self.assertEqual(self.store.get(CASE_ID), before)
        self.assertEqual(hashlib.sha256(ARTIFACT.read_bytes()).hexdigest(), ARTIFACT_SHA256)
        self.assertEqual(self.store.jobs(CASE_ID), [])
        self.assertEqual(self.azure.mock_calls, [])
        route = f"/api/runs/{CASE_ID}"
        self.assertEqual(self.client.post(route + "/archive", json={"archived": True},
                                         auth=self.auth, headers=self.headers).status_code, 200)
        self.assertFalse(self.client.get(self.url, auth=self.auth).json["uploadAllowed"])
        self.assertEqual(self.post(content).status_code, 409)
        self.assertEqual(self.client.get(download_url, auth=self.auth).data, content)
        self.assertEqual(self.client.post(route + "/archive", json={"archived": False},
                                         auth=self.auth, headers=self.headers).status_code, 200)
        self.assertFalse(seed_assessment_case(self.store))
        self.assertEqual(len(self.client.get(self.url, auth=self.auth).json["uploads"]), 2)
        self.assertEqual(self.store.get(CASE_ID)["stages"], before["stages"])
        self.assertEqual(self.client.delete(route, auth=self.auth, headers=self.headers).status_code, 409)
        with self.assertRaises(sqlite3.IntegrityError):
            with self.store.connect() as db:
                db.execute("DELETE FROM runs WHERE id=?", (CASE_ID,))

    def test_curated_case_scope_and_precise_identity_reject_forged_imported_records(self):
        other_id = self.run["id"]
        self.use_curated_case()
        for change in ({"source": "example-source"}, {"instance": "OTHER"},
                       {"targetBuild": "2022"}, {"sourceBuild": "16.0.1.1"}):
            with self.subTest(scope=change):
                self.assertEqual(self.post(scope={**self.scope, **change}).status_code, 409)
        changes = ({"kind": "other"}, {"previewSnapshot": None}, {"previewSnapshot": {}},
                   {"assessmentCase": {**self.run["assessmentCase"], "artifactSha256": "0" * 64}},
                   {"source": "other"}, {"instanceName": "OTHER"}, {"targetBuild": "17.0.1.1"},
                   {"targets": [{"server": "other", "instance": "MSSQLSERVER"}]},
                   {"stages": {"assess": {"status": "passed", "checks": []}}})
        for change in changes:
            with self.subTest(record=change):
                self.store.save({**self.run, **change})
                self.assertFalse(self.client.get(self.url, auth=self.auth).json["uploadAllowed"])
                self.assertEqual(self.post().status_code, 409)
        self.store.save({**self.run, "id": other_id})
        self.url = f"/api/runs/{other_id}/upgrade-assessment"
        self.assertFalse(self.client.get(self.url, auth=self.auth).json["uploadAllowed"])
        self.assertEqual(self.post().status_code, 409)

    def test_curated_case_atomic_recheck_prevents_archive_marker_and_scope_races(self):
        self.use_curated_case()
        service = self.app.extensions["upgrade_assessment"]
        read = service.read
        for change in ({"archived": True}, {"previewSnapshot": None}, {"assessmentCase": {}},
                       {"source": "other"}, {"targetBuild": "17.0.1.1"}):
            with self.subTest(change=change):
                self.store.save(self.run)
                def change_after_read(run_id):
                    state = read(run_id)
                    self.store.save({**self.run, **change})
                    return state
                with patch.object(service, "read", side_effect=change_after_read):
                    self.assertEqual(self.post().status_code, 409)
                with self.store.connect() as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM upgrade_assessment_uploads").fetchone()[0], 0)

    def test_original_bytes_append_only_metadata_and_no_native_or_run_mutation(self):
        before = self.store.get(self.run["id"])
        content = b'\xef\xbb\xbf{\r\n "findings": [], "status": "passed"\r\n}\r\n'
        first = self.post(content)
        self.assertEqual(first.status_code, 201)
        dto = first.json
        self.assertEqual(dto["sha256"], hashlib.sha256(content).hexdigest())
        self.assertEqual(dto["sizeBytes"], len(content))
        self.assertEqual(dto["operatorDeclaredScope"], self.scope)
        self.assertFalse(dto["formatRecognized"])
        self.assertFalse(dto["scopeValidated"])
        self.assertEqual(dto["compatibilityStatus"], "Not assessed")
        self.assertEqual(dto["status"], "uploaded-awaiting-format-and-scope-validation")
        self.assertTrue(dto["createdAt"])
        second = self.post(content)
        self.assertNotEqual(second.json["id"], dto["id"])
        listed = self.client.get(self.url, auth=self.auth).json
        self.assertEqual(len(listed["uploads"]), 2)
        self.assertEqual(listed["compatibilityStatus"], "Not assessed")
        download = self.client.get(self.url + "/" + dto["id"] + "/download", auth=self.auth)
        self.assertEqual(download.data, content)
        self.assertEqual(download.mimetype, "application/octet-stream")
        self.assertIn("attachment;", download.headers["Content-Disposition"])
        self.assertEqual(download.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(before, self.store.get(self.run["id"]))
        self.assertEqual(self.store.jobs(self.run["id"]), [])
        self.assertEqual(self.azure.mock_calls, [])

    def test_invalid_json_and_ambiguous_numbers_or_keys_rejected(self):
        for content in (b"", b"null", b"42", b'"text"', b"{", b'{"a":NaN}',
                        b'{"a":1,"a":2}', b"\xff", b"[" * 1500):
            with self.subTest(content=content[:30]):
                self.assertEqual(self.post(content).status_code, 400)
        self.assertEqual(self.post(b"[]").status_code, 201)

    def test_size_limits_report_scope_and_multipart(self):
        self.assertEqual(self.post(b" " * (MAX_REPORT_BYTES + 1)).status_code, 413)
        self.assertEqual(self.post(scope={"databases": ["a" * 9000]}).status_code, 413)
        response = self.client.post(self.url, data={"scope": "{}"}, auth=self.auth, headers=self.headers)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.get(self.url, auth=self.auth).json["uploads"], [])

    def test_filename_is_plain_and_not_path_or_header_material(self):
        for filename in ("../assessment.json", "C:\\private\\report.json", ".json", "a..json",
                         "report.html", "a" * 126 + ".json", "x\r\nbad.json"):
            with self.subTest(filename=filename):
                self.assertIn(self.post(filename=filename).status_code, (400, 409))

    def test_operator_scope_matches_immutable_known_facts(self):
        for change in ({"source": "other-host"}, {"instance": "OTHER"}, {"targetBuild": "17.0.1.1"},
                       {"sourceBuild": "16.0.1.1"}, {"databases": ["NotRecorded"]},
                       {"databases": ["ActualDb", "actualdb"]}, {"databases": [""]},
                       {"databases": ["a\nb"]}, {"unexpected": True}, {"source": ""}):
            with self.subTest(change=change):
                self.assertEqual(self.post(scope={**self.scope, **change}).status_code, 409)
        self.assertEqual(self.client.get(self.url, auth=self.auth).json["uploads"], [])

    def test_unknown_database_and_source_build_not_misrepresented_as_validated(self):
        self.run.pop("baseline")
        self.store.save(self.run)
        response = self.post(scope={**self.scope, "databases": ["OperatorDeclaredOnly"]})
        self.assertEqual(response.status_code, 201)
        self.assertFalse(response.json["scopeValidated"])
        self.assertIsNone(response.json["recordedScopeAtUpload"]["sourceBuild"])
        self.assertEqual(response.json["recordedScopeAtUpload"]["databaseNames"], [])

    def test_download_is_authenticated_run_bound_and_digest_checked(self):
        dto = self.post().json
        url = self.url + "/" + dto["id"] + "/download"
        self.assertEqual(self.client.get(url).status_code, 401)
        other = self.store.create()
        other_url = f'/api/runs/{other["id"]}/upgrade-assessment/{dto["id"]}/download'
        self.assertEqual(self.client.get(other_url, auth=self.auth).status_code, 404)
        with self.store.connect() as db:
            db.execute("UPDATE upgrade_assessment_uploads SET original=? WHERE id=?", (b"tampered", dto["id"]))
        self.assertEqual(self.client.get(url, auth=self.auth).status_code, 409)

    def test_auth_csrf_and_archived_or_snapshot_gates(self):
        self.assertEqual(self.client.get(self.url).status_code, 401)
        self.assertEqual(self.client.post(self.url, auth=self.auth).status_code, 403)
        for change in ({"archived": True}, {"previewSnapshot": {}}, {"kind": "read-only-assessment-case"},
                       {"targets": [], "source": None}):
            with self.subTest(change=change):
                self.store.save({**self.run, **change})
                self.assertFalse(self.client.get(self.url, auth=self.auth).json["uploadAllowed"])
                self.assertEqual(self.post().status_code, 409)

    def test_write_rechecks_archive_snapshot_and_read_only_case_after_validation(self):
        service = self.app.extensions["upgrade_assessment"]
        read = service.read
        for change in ({"archived": True}, {"previewSnapshot": {}}, {"kind": "read-only-assessment-case"}):
            with self.subTest(change=change):
                self.store.save(self.run)
                def seal_after_read(run_id):
                    state = read(run_id)
                    self.store.save({**self.run, **change})
                    return state
                with patch.object(service, "read", side_effect=seal_after_read):
                    response = self.post()
                self.assertEqual(response.status_code, 409)
                with self.store.connect() as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM upgrade_assessment_uploads").fetchone()[0], 0)

    def test_intake_evidence_protects_otherwise_empty_draft_from_delete(self):
        self.run.pop("baseline")
        self.store.save(self.run)
        self.assertEqual(self.post().status_code, 201)
        response = self.client.delete(f'/api/runs/{self.run["id"]}', auth=self.auth, headers=self.headers)
        self.assertEqual(response.status_code, 409)
        self.assertIn("uploaded assessment evidence", response.json["error"])
        self.assertEqual(len(self.client.get(self.url, auth=self.auth).json["uploads"]), 1)
        with self.assertRaises(sqlite3.IntegrityError):
            with self.store.connect() as db:
                db.execute("DELETE FROM runs WHERE id=?", (self.run["id"],))
        with patch.object(self.app.extensions["upgrade_assessment"], "read", return_value={"uploads": []}):
            raced = self.client.delete(f'/api/runs/{self.run["id"]}', auth=self.auth, headers=self.headers)
        self.assertEqual(raced.status_code, 409)


class SSMSObservedReportTests(unittest.TestCase):
    def setUp(self):
        self.report = synthetic_ssms_report()
        self.metadata = {"operatorDeclaredScope": {"source": "fixture-host", "instance": "MSSQLSERVER",
                                                  "targetBuild": "16.0.4325.4", "databases": ["ActualDb"]},
                         "recordedScopeAtUpload": {"targets": [{"source": "fixture-host", "instance": "MSSQLSERVER"}],
                                                  "sourceBuild": "15.0.4455.2", "targetBuild": "16.0.4325.4"}}

    def view(self, report=None, metadata=None):
        content = json.dumps(self.report if report is None else report).encode()
        return report_validation({**(self.metadata if metadata is None else metadata),
                                  "sha256": hashlib.sha256(content).hexdigest()}, content)

    def test_completed_empty_report_is_not_approval_or_instance_binding(self):
        result = self.view()
        self.assertTrue(result["formatRecognized"])
        self.assertFalse(result["scopeValidated"])
        self.assertEqual(result["compatibilityStatus"], "Not assessed")
        self.assertEqual(result["report"]["reportedRecommendationCount"], 0)
        self.assertEqual(result["report"]["startedOn"], self.report["StartedOn"])
        self.assertTrue(result["report"]["emptyCompatibilityResult"])
        bindings = {binding["field"]: binding["status"] for binding in result["bindings"]}
        self.assertEqual(bindings["Database host"], "matched")
        self.assertEqual(bindings["Source build"], "matched")
        self.assertEqual(bindings["Target major release"], "matched")
        self.assertEqual(bindings["Declared database coverage"], "matched")
        self.assertEqual(bindings["Server endpoint identity"], "not-validated")
        self.assertEqual(bindings["SQL instance"], "operator-declared-only")
        self.assertIn("SQL Server 2025", result["report"]["currencyNotice"])

    def test_shape_types_dates_duplicates_and_unknown_statuses_are_not_recognized(self):
        changes = [
            lambda r: r.update(Status=[]), lambda r: r.update(Status="Unknown"),
            lambda r: r.update(EvaluateCompatibilityIssues=1),
            lambda r: r.update(EvaluateFeatureParity="false"),
            lambda r: r.update(StartedOn="2020-01-02T03:04:05"),
            lambda r: r.update(StartedOn="2020-99-99T03:04:05Z"),
            lambda r: r.update(EndedOn="2019-01-01T00:00:00Z"),
            lambda r: r.update(SourcePlatform="AzureSqlDatabase"),
            lambda r: r.update(TargetPlatform="SqlServerWindows2025"),
            lambda r: r.update(DmaVersion={"unobserved": "version"}),
            lambda r: r.update(ExtraField=True), lambda r: r.update(Databases=[]),
            lambda r: r["Databases"].append(dict(r["Databases"][0], Name="actualdb")),
            lambda r: r["ServerInstances"].append(dict(r["ServerInstances"][0])),
            lambda r: r["Databases"][0].update(Status={}),
            lambda r: r["Databases"][0].update(SizeMB=True),
            lambda r: r["Databases"][0].update(SizeMB=float("inf")),
            lambda r: r["Databases"][0].update(CompatibilityLevel=[]),
            lambda r: r["Databases"][0].update(CompatibilityLevel="CompatLevel160"),
            lambda r: r["Databases"][0].update(ServerVersion="SQL Server 2019"),
            lambda r: r["ServerInstances"][0].update(AssessmentRecommendations={}),
        ]
        for index, mutate in enumerate(changes):
            with self.subTest(case=index):
                report = json.loads(json.dumps(self.report))
                mutate(report)
                result = self.view(report)
                self.assertFalse(result["formatRecognized"])
                self.assertIsNone(result["report"])
                self.assertTrue(result["issues"])

    def test_failed_partial_other_modes_and_uninspected_recommendations_are_not_zero_findings(self):
        for change in ("failed", "partial-row", "other-mode", "recommendations"):
            with self.subTest(change=change):
                report = json.loads(json.dumps(self.report))
                if change == "failed":
                    report["Status"] = "Failed"
                elif change == "partial-row":
                    report["Databases"][0]["Status"] = "Partial"
                elif change == "other-mode":
                    report["EvaluateCompatibilityIssues"] = False
                else:
                    report["Databases"][0]["AssessmentRecommendations"] = [{"uninspected": "<script>fixture</script>"}]
                result = self.view(report)
                self.assertTrue(result["formatRecognized"])
                self.assertFalse(result["report"]["emptyCompatibilityResult"])
                self.assertFalse(result["scopeValidated"])
                self.assertEqual(result["compatibilityStatus"], "Not assessed")
                if change == "recommendations":
                    self.assertEqual(result["report"]["reportedRecommendationCount"], 1)
                    self.assertEqual(result["report"]["coverage"]["recommendationDetails"], "not-inspected")
                    self.assertNotIn("<script>", json.dumps(result))

    def test_coverage_separates_declared_missing_partial_failed_and_outside_rows(self):
        self.metadata["operatorDeclaredScope"]["databases"] = ["actualdb", "MissingDb"]
        row = self.report["Databases"][0]
        self.report["Databases"].extend([
            dict(row, Name="PartialDb", Status="Partial"),
            dict(row, Name="FailedDb", Status="Failed"),
        ])
        before = json.dumps([self.report, self.metadata])
        result = self.view()
        self.assertTrue(result["formatRecognized"])
        coverage = result["report"]["coverage"]
        self.assertEqual(coverage["operatorDeclaredDatabases"], ["actualdb", "MissingDb"])
        self.assertEqual(coverage["completedDatabases"], ["ActualDb"])
        self.assertEqual(coverage["partialDatabases"], ["PartialDb"])
        self.assertEqual(coverage["failedDatabases"], ["FailedDb"])
        self.assertEqual(coverage["declaredNotReported"], ["MissingDb"])
        self.assertEqual(coverage["reportedNotDeclared"], ["PartialDb", "FailedDb"])
        self.assertIsNone(coverage["skippedDatabases"])
        self.assertEqual(coverage["workloadCoverage"], "unknown")
        self.assertEqual(coverage["recommendationDetails"], "no-items-reported")
        self.assertFalse(result["report"]["emptyCompatibilityResult"])
        self.assertFalse(result["scopeValidated"])
        self.assertTrue(any("Missing rows do not prove" in issue for issue in result["issues"]))
        self.assertEqual(json.dumps([self.report, self.metadata]), before)

    def test_empty_declaration_does_not_infer_selection_from_reported_rows(self):
        self.metadata["operatorDeclaredScope"]["databases"] = []
        result = self.view()
        coverage = result["report"]["coverage"]
        self.assertEqual(coverage["operatorDeclaredDatabases"], [])
        self.assertEqual(coverage["reportedNotDeclared"], ["ActualDb"])
        self.assertEqual(coverage["declaredNotReported"], [])
        self.assertIsNone(coverage["skippedDatabases"])
        self.assertEqual(coverage["workloadCoverage"], "unknown")
        self.assertFalse(result["scopeValidated"])

    def test_provenance_is_bound_to_original_not_declared_or_invented_tool_version(self):
        self.metadata["toolVersion"] = "operator-supplied-version"
        result = self.view()
        original = json.dumps(self.report).encode()
        provenance = result["report"]["provenance"]
        self.assertEqual(provenance["originalSha256"], hashlib.sha256(original).hexdigest())
        self.assertIsNone(provenance["toolVersion"])
        self.assertIn("DmaVersion is empty", provenance["toolVersionReason"])
        self.assertFalse(result["scopeValidated"])
        self.assertEqual(result["compatibilityStatus"], "Not assessed")
        self.report["DmaVersion"] = {"Version": "uninspected"}
        unknown = self.view()
        self.assertFalse(unknown["formatRecognized"])
        self.assertIsNone(unknown["report"], "Unknown shapes must not acquire derived coverage or provenance")

    def test_mismatched_host_build_target_and_database_scope_remain_separate(self):
        self.report["Databases"][0].update(ServerName="other-host", ServerVersion="15.0.4000.1")
        metadata = json.loads(json.dumps(self.metadata))
        metadata["recordedScopeAtUpload"]["targetBuild"] = "17.0.1.1"
        metadata["operatorDeclaredScope"]["targetBuild"] = "17.0.1.1"
        metadata["operatorDeclaredScope"]["databases"] = ["DifferentDb"]
        result = self.view(metadata=metadata)
        bindings = {binding["field"]: binding["status"] for binding in result["bindings"]}
        for field in ("Database host", "Source build", "Target major release", "Declared database coverage"):
            self.assertEqual(bindings[field], "not-validated")
        self.assertFalse(result["scopeValidated"])
        self.assertTrue(result["formatRecognized"], "Recognized structure does not prove scope")

    def test_original_digest_and_duplicate_keys_block_interpretation(self):
        for content in (b'{"Name":"a","Name":"b"}', b'{"a":NaN}', b"[" * 1500):
            result = report_validation({"sha256": hashlib.sha256(content).hexdigest()}, content)
            self.assertFalse(result["formatRecognized"])
            self.assertTrue(result["issues"])
        result = report_validation({"sha256": "0" * 64}, json.dumps(self.report).encode())
        self.assertEqual(result["status"], "integrity-error")
        self.assertIsNone(result["report"])


if __name__ == "__main__":
    unittest.main()
