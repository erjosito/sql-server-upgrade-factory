"""Register reviewed guidance in an existing customer-owned Foundry project."""
import argparse
import json
import re
from pathlib import Path

from factory import Azure, knowledge_pack
from configuration import foundry_endpoint
from knowledge_base import register_version


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--register-only", action="store_true", required=True)
    parser.add_argument("--project-endpoint", required=True)
    parser.add_argument("--model-deployment", required=True)
    parser.add_argument("--agent-name", default="sql-upgrade-expert")
    args = parser.parse_args()
    endpoint = foundry_endpoint(args.project_endpoint)
    if not all(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value)
               for value in (args.agent_name, args.model_deployment)):
        parser.error("Agent and model deployment names must use letters, numbers, underscores or hyphens.")
    root = Path(__file__).parent
    azure = Azure()
    pack = knowledge_pack(root / "knowledge")
    record = register_version(azure, pack, endpoint, args.agent_name, args.model_deployment)
    (root / "agents" / "deployment.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    print("Registration record saved. Configure the agent identity's model access and verify authenticated advice.")


if __name__ == "__main__":
    main()
