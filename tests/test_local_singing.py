"""Local model server boundaries, without the optional inference dependencies."""

import http.client
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import Mock

from scripts.singing import LocalSite


class QuietHandler(LocalSite):
    def log_message(self, *args):
        pass


class SingingTest(unittest.TestCase):
    def test_only_same_origin_pcm_reaches_model(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler) as server:
            server.recognize = Mock(return_value="example")
            thread = threading.Thread(target=server.serve_forever, args=(0.02,))
            thread.start()
            host = f"127.0.0.1:{server.server_port}"
            pcm = bytes(64000)

            def post(body, **headers):
                defaults = {"Origin": "http://" + host, "Content-Type": "application/octet-stream"}
                client = http.client.HTTPConnection(host, timeout=3)
                try:
                    client.request("POST", "/sing", body, defaults | headers)
                    res = client.getresponse()
                    res.read()
                    return res.status
                finally:
                    client.close()

            try:
                self.assertEqual(post(pcm, Origin="https://example.org"), 403)
                self.assertEqual(post(pcm, Host="example.org"), 403)
                self.assertEqual(post(pcm, **{"Content-Type": "text/plain"}), 403)
                self.assertEqual(post(pcm + b"x"), 400)
                self.assertEqual(post(b""), 400)
                server.recognize.assert_not_called()
                self.assertEqual(post(pcm), 200)
                server.recognize.assert_called_once_with(pcm)
            finally:
                server.shutdown()
                thread.join()
