import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import deployment
import deploy_all
import rename_release as rename
from install_codex_sync import merge_mcp
import tomllib


def service(namespace, name, port=None):
    return {"kind": "Service", "metadata": {"namespace": namespace, "name": name},
            "spec": {"type": "NodePort" if port else "ClusterIP", "ports": [{"port": 8080, **({"nodePort": port} if port else {})}]}}


class RenameTest(unittest.TestCase):
    def test_api_key_aliases_preserve_priority_and_explicit_empty_values(self):
        self.assertEqual({"AGENTIC_API_KEY": "previous"}, deployment.normalize_settings(
            {"TUAI_API_KEY": "old", "SELFAWARE_API_KEY": "previous"}))
        self.assertEqual({"AGENTIC_API_KEY": ""}, deployment.normalize_settings(
            {"TUAI_API_KEY": "old", "SELFAWARE_API_KEY": "previous", "AGENTIC_API_KEY": ""}))

    def test_migration_uses_the_namespace_that_owns_the_public_service(self):
        for namespace in ("tuai", "selfaware", "agentic"):
            with self.subTest(namespace=namespace):
                resources = [service(name, name, 30881 if name == namespace else None)
                             for name in ("tuai", "selfaware", "agentic")]
                with patch.object(deploy_all, "remote") as remote:
                    remote.return_value.stdout = json.dumps({"items": resources})
                    self.assertEqual(namespace, deploy_all.deployment_namespace("test-host"))

    def test_private_settings_keep_legacy_auth_and_prefer_new_key(self):
        with patch.dict('os.environ', {}, clear=True):
            self.assertEqual("legacy", deployment.settings(base={"SELFAWARE_API_KEY": "legacy"})["AGENTIC_API_KEY"])
            self.assertNotIn("OTHER_APP_KEY", deployment.settings(base={"OTHER_APP_KEY": "private"}))
        with patch.dict('os.environ', {"SELFAWARE_API_KEY": "old", "AGENTIC_API_KEY": "new"}, clear=True):
            values = deployment.settings()
            self.assertEqual("new", values["AGENTIC_API_KEY"])
            self.assertNotIn("SELFAWARE_API_KEY", values)

    def test_mcp_connection_rename_keeps_auth_headers_and_other_servers(self):
        original = '[mcp_servers.selfaware]\nurl="https://example.test/mcp"\nbearer_token_env_var="SELFAWARE_API_KEY"\n[mcp_servers.selfaware.http_headers]\nX-Client="codex"\n[mcp_servers.other]\ncommand="keep"\n'
        merged = tomllib.loads(merge_mcp(original, "https://example.test/mcp"))["mcp_servers"]
        self.assertNotIn("selfaware", merged)
        self.assertEqual("SELFAWARE_API_KEY", merged["agentic"]["bearer_token_env_var"])
        self.assertEqual({"X-Client": "codex"}, merged["agentic"]["http_headers"])
        self.assertEqual({"command": "keep"}, merged["other"])

    def test_embedding_rename_preserves_immutable_image_and_persisted_models(self):
        resource = {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "selfaware-embeddings", "namespace": "selfaware", "uid": "old"},
                    "spec": {"selector": {"matchLabels": {"app": "selfaware-embeddings"}}, "template": {"metadata": {"labels": {"app": "selfaware-embeddings"}},
                              "spec": {"containers": [{"name": "ollama", "image": "registry/tuai/embeddings@sha256:fixed"}],
                                       "volumes": [{"hostPath": {"path": "/var/lib/tuai/ollama/models"}}]}}}}
        result = rename.renamed_embedding(resource)
        self.assertEqual("agentic-embeddings", result["metadata"]["name"])
        self.assertEqual("agentic-embeddings", result["spec"]["selector"]["matchLabels"]["app"])
        self.assertEqual(resource["spec"]["template"]["spec"], result["spec"]["template"]["spec"])
        self.assertEqual("selfaware", resource["metadata"]["namespace"])
        self.assertNotIn("uid", result["metadata"])

    def test_partial_port_handoff_can_restore_original_services(self):
        resources = [service("selfaware", "selfaware", 30881), service("selfaware", "selfaware-ui", 30882)]
        state = {(r["metadata"]["namespace"], r["metadata"]["name"]): copy.deepcopy(r) for r in resources}
        state.update({("agentic", name): service("agentic", name) for name in ("agentic", "agentic-ui")})
        failed = False
        def patch_service(resource, port=None):
            nonlocal failed
            if resource["metadata"]["name"] == "agentic-ui" and port and not failed:
                failed = True
                raise RuntimeError("simulated cutover failure")
            resource["spec"].update(rename.service_patch(resource, port)["spec"])
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / "legacy.json").write_text(json.dumps(resources))
            with patch.object(rename, "get", side_effect=lambda kind, name, namespace: state.get((namespace, name)) if kind == "service" else None), \
                 patch.object(rename, "patch_service", side_effect=patch_service):
                with self.assertRaisesRegex(RuntimeError, "simulated"):
                    rename.activate(directory, 30881, 30882)
                rename.rollback(directory)
        self.assertEqual(30881, state[("selfaware", "selfaware")]["spec"]["ports"][0]["nodePort"])
        self.assertEqual(30882, state[("selfaware", "selfaware-ui")]["spec"]["ports"][0]["nodePort"])
        self.assertTrue(all(state[("agentic", name)]["spec"]["type"] == "ClusterIP" for name in ("agentic", "agentic-ui")))


if __name__ == "__main__":
    unittest.main()
