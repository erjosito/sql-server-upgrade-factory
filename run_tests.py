"""Run offline tests with synthetic configuration, never the caller's Azure scope."""
import os
import unittest
from pathlib import Path
from unittest.mock import patch


if __name__ == "__main__":
    for name in list(os.environ):
        if name.startswith("FACTORY_") or name in ("AZURE_SUBSCRIPTION_ID", "WEBSITE_SITE_NAME"):
            del os.environ[name]
    os.environ.update({
        "AZURE_SUBSCRIPTION_ID": "11111111-1111-4111-8111-111111111111",
        "FACTORY_ARC_RESOURCE_GROUP": "example-arc",
        "FACTORY_COMPUTE_RESOURCE_GROUP": "example-compute",
        "FACTORY_SOURCE_HOST": "example-source",
        "FACTORY_OWNER_ID": "22222222-2222-4222-8222-222222222222",
        "FACTORY_LOCATION": "westeurope",
        "FACTORY_STORAGE_ACCOUNT": "exampleevidence",
        "FACTORY_EXECUTION_ENABLED": "false",
        "FACTORY_LAB_ENABLED": "true",
        "FACTORY_EXAMPLES_ENABLED": "false",
        "FACTORY_PASSWORD": "",
        "WEBSITE_SITE_NAME": "",
    })
    suite = unittest.defaultTestLoader.discover(str(Path(__file__).parent))
    with patch("requests.sessions.Session.request", side_effect=AssertionError("Offline tests forbid real HTTP requests.")):
        result = unittest.TextTestRunner(verbosity=1).run(suite)
    raise SystemExit(not result.wasSuccessful())
