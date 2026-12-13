"""Interfaces futures exclusivement désactivées ; aucun accès réseau."""

CONNECTORS_ENABLED = False


class DisabledConnector:
    name = "disabled"

    @property
    def enabled(self):
        return False

    def check_config(self):
        return {
            "name": self.name,
            "enabled": False,
            "configured": False,
            "reason": "connecteur désactivé",
        }

    def send(self, payload):
        raise RuntimeError("connecteur désactivé")


class WordPressConnector(DisabledConnector):
    name = "wordpress"


class AmazonConnector(DisabledConnector):
    """Point d'extension PA-API ; aucune implémentation distante."""

    name = "amazon-pa-api"


class YouTubeConnector(DisabledConnector):
    name = "youtube"


class TikTokConnector(DisabledConnector):
    name = "tiktok"
