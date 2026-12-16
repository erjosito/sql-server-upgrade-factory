"""Bounded Azure evidence reads, without guest execution or resource mutation."""
import json
import time
from urllib.parse import urlsplit

from factory import GateError

ARM = "https://management.azure.com"


class AzureReads:
    def __init__(self, azure, deadline, max_bytes=1024 * 1024):
        self.azure, self.deadline = azure, deadline
        self.max_bytes = max_bytes

    def json(self, method, url, body=None, logs=False):
        parsed = urlsplit(url)
        allowed = (method == "POST" and parsed.netloc == "api.loganalytics.azure.com" if logs
                   else method == "GET" and parsed.netloc == "management.azure.com")
        if not allowed or parsed.scheme != "https" or parsed.fragment:
            raise GateError("Unexpected Azure evidence destination or operation.")
        if not hasattr(self.azure, "credential") or not hasattr(self.azure, "http"):
            raise GateError("A read-only Azure credential and HTTP transport are required.")
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise GateError("Azure evidence collection time budget exhausted; coverage is incomplete.")
        scope = "https://api.loganalytics.io/.default" if logs else ARM + "/.default"
        token = self.azure.credential.get_token(scope).token
        with self.azure.http.request(method, url, json=body,
                                     headers={"Authorization": "Bearer " + token},
                                     timeout=(min(5, remaining), min(15, remaining)),
                                     allow_redirects=False, stream=True) as response:
            if response.status_code != 200:
                status = response.status_code
                if status == 429:
                    raise GateError("Azure evidence throttled (HTTP 429); refresh later or narrow scope. No automatic retry.")
                raise GateError(("Azure evidence access denied" if status in (401, 403) else "Azure evidence request failed")
                                + f" (HTTP {status}); verify scoped read/query access and connectivity.")
            data = bytearray()
            for chunk in response.iter_content(64 * 1024):
                data.extend(chunk)
                if len(data) > self.max_bytes or time.monotonic() > self.deadline:
                    raise GateError("Azure evidence response exceeded the size/time budget; coverage is incomplete.")
        def invalid_number(value):
            raise GateError("Azure evidence response contains a nonfinite number.")
        result = json.loads(data, parse_constant=invalid_number)
        if not isinstance(result, dict) or result.get("error"):
            raise GateError("Azure evidence returned an invalid or partial response; coverage is incomplete.")
        return result

    def get(self, path):
        return self.json("GET", ARM + path)

    def list(self, path):
        url = ARM + path
        prefix = urlsplit(url).path.casefold()
        seen, rows = set(), []
        for _ in range(4):
            if url in seen:
                raise GateError("Azure evidence pagination repeated; coverage is incomplete.")
            seen.add(url)
            page = self.json("GET", url)
            values = page.get("value")
            if not isinstance(values, list) or not all(isinstance(item, dict) for item in values):
                raise GateError("Invalid Azure evidence resource list.")
            rows.extend(values)
            if len(rows) > 32:
                raise GateError("Azure evidence resource limit exceeded; narrow the configured scope.")
            url = page.get("nextLink")
            if not url:
                return rows
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or parsed.netloc != "management.azure.com"
                    or parsed.path.casefold() != prefix or parsed.fragment):
                raise GateError("Unexpected Azure evidence pagination destination.")
        raise GateError("Azure evidence pagination limit exceeded; coverage is incomplete.")
