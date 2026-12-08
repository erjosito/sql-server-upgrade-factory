"""Register reviewed guidance in an existing customer-owned Foundry project."""
import argparse
import hashlib
import json
import re
from pathlib import Path

from factory import Azure, advisory_schema, knowledge_pack
from configuration import foundry_endpoint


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
    pack = knowledge_pack()
    instructions = (root / "agents" / "sql-upgrade-expert.md").read_text(encoding="utf-8")
    instructions += "\n\nThe following reviewed reference corpus is part of this agent version.\n\n" + pack["corpus"]
    instructions += "\n\nCitable document registry:\n" + "\n".join(
        f"- {document['id']}: {document['title']}" for document in pack["documents"])
    token = azure.credential.get_token("https://ai.azure.com/.default").token
    headers = {"Authorization": "Bearer " + token}
    existing = azure.http.get(endpoint + f"/agents/{args.agent_name}?api-version=v1", headers=headers, timeout=60)
    definition = {"kind": "prompt", "model": args.model_deployment, "instructions": instructions,
                  "text": {"format": {"type": "json_schema", "name": "upgrade_advisory", "strict": True,
                                     "schema": advisory_schema([d["id"] for d in pack["documents"]])}}}
    if existing.status_code == 404:
        url, body = endpoint + "/agents?api-version=v1", {"name": args.agent_name, "definition": definition}
    else:
        existing.raise_for_status()
        url, body = endpoint + f"/agents/{args.agent_name}/versions?api-version=v1", {"definition": definition}
    response = azure.http.post(url, headers=headers, json=body, timeout=120)
    response.raise_for_status()
    response = azure.http.get(endpoint + f"/agents/{args.agent_name}?api-version=v1", headers=headers, timeout=60)
    response.raise_for_status()
    agent = response.json()
    version = agent["versions"]["latest"]
    record = {"projectEndpoint": endpoint, "agentName": args.agent_name,
              "knowledgeSha256": hashlib.sha256(pack["corpus"].encode()).hexdigest(),
              "agentId": agent["id"], "agentVersion": version["version"],
              "state": agent["state"], "configurationState": agent["configuration_state"]}
    (root / "agents" / "deployment.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    print("Registration record saved. Configure the agent identity's model access and verify authenticated advice.")


if __name__ == "__main__":
    main()
