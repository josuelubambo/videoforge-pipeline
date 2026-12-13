import ast
import unittest
from pathlib import Path

from twpipe import chain, connectors


class ConnectorTests(unittest.TestCase):
    def test_disabled(self):
        for cls in (
            connectors.WordPressConnector, connectors.AmazonConnector,
            connectors.YouTubeConnector, connectors.TikTokConnector,
        ):
            connector = cls()
            self.assertFalse(connector.enabled)
            self.assertFalse(connector.check_config()["enabled"])
            with self.assertRaises(AttributeError):
                connector.enabled = True
            with self.assertRaisesRegex(RuntimeError, "connecteur désactivé"):
                connector.send({"example": True})

    def test_no_network_imports(self):
        forbidden = {"urllib.request", "http.client", "socket", "requests"}
        for module in (chain, connectors):
            tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [item.name for item in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                    names.extend(
                        f"{node.module}.{item.name}" for item in node.names
                    )
                for name in names:
                    self.assertFalse(any(
                        name == blocked or name.startswith(blocked + ".")
                        for blocked in forbidden
                    ), name)
