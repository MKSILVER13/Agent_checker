import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from live import app as voice


class WebhookTests(unittest.TestCase):
    def test_authorized_answer_returns_audio_endpoint_without_contacting_provider(self):
        with patch.object(voice, "PUBLIC_BASE_URL", "https://voice.example"), patch.object(voice, "VONAGE_WEBHOOK_TOKEN", "test-only-token"):
            with TestClient(voice.app) as client:
                response = client.get("/voice?token=test-only-token")
                self.assertEqual(response.status_code, 200)
                endpoint = response.json()[0]["endpoint"][0]
                self.assertEqual(endpoint["uri"], "wss://voice.example/media-stream")
                self.assertEqual(endpoint["content-type"], "audio/l16;rate=16000")

    def test_unauthorized_answer_and_socket_are_rejected(self):
        with patch.object(voice, "PUBLIC_BASE_URL", "https://voice.example"), patch.object(voice, "VONAGE_WEBHOOK_TOKEN", "test-only-token"):
            with TestClient(voice.app) as client:
                self.assertEqual(client.get("/voice").status_code, 403)
                with self.assertRaises(WebSocketDisconnect) as error:
                    with client.websocket_connect("/media-stream"):
                        pass
                self.assertEqual(error.exception.code, 1008)

    def test_missing_configuration_is_reported(self):
        with patch.object(voice, "PUBLIC_BASE_URL", ""):
            with TestClient(voice.app) as client:
                self.assertEqual(client.get("/voice").status_code, 500)
                self.assertEqual(client.get("/health").status_code, 200)


if __name__ == "__main__":
    unittest.main()
