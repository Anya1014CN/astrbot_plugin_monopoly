"""Contract tests for QQ material upload and authenticated/presigned transport separation."""
import hashlib
import io
import types
import unittest
import urllib.error
from unittest.mock import MagicMock, patch

from PIL import Image

from astrbot_plugin_monopoly.qqmedia import MarkdownMaterials, _put_image


class MaterialTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.data = io.BytesIO()
        Image.new("RGB", (12, 8), "green").save(self.data, format="PNG")
        self.data = self.data.getvalue()
        self.md5 = hashlib.md5(self.data).hexdigest()
        self.materials = MarkdownMaterials()
        self.requests = []
        self.responses = {}
        self.api = types.SimpleNamespace(_http=types.SimpleNamespace(request=self.request))
        class Route:
            def __init__(self, method, path):
                self.method, self.path = method, path
        patcher = patch.dict("sys.modules", {"botpy.http": types.SimpleNamespace(Route=Route)})
        patcher.start()
        self.addCleanup(patcher.stop)
        put = patch("astrbot_plugin_monopoly.qqmedia._put_image", return_value=self.md5)
        self.put = put.start()
        self.addCleanup(put.stop)

    async def request(self, route, **kwargs):
        self.requests.append((route.method, route.path, kwargs))
        self.assertEqual(route.DOMAIN, "api.bot.qq.com")
        if route.path in self.responses:
            result = self.responses[route.path]
            if isinstance(result, Exception):
                raise result
            return result
        if route.path.endswith("/prepare"):
            return {"upload_id": "upload-1", "presigned_url": "https://cos.qq.example/upload?signature=private"}
        if route.path.endswith("/complete"):
            return {"image_id": "image-1", "url": "qqbot-media://image/v1/token_abc-123"}
        if route.method == "DELETE":
            return {}
        raise AssertionError("Unexpected route")

    async def test_prepare_put_complete_hashes_size_and_cleanup(self):
        image_id, reference, width, height = await self.materials.upload(self.api, self.data)
        self.assertEqual((image_id, width, height), ("image-1", 12, 8))
        self.assertTrue(reference.startswith("qqbot-media://"))
        payload = self.requests[0][2]["json"]
        self.assertEqual(payload["md5"], self.md5)
        self.assertEqual(payload["sha1"], hashlib.sha1(self.data).hexdigest())
        self.assertEqual(payload["file_size"], len(self.data))
        self.assertEqual(payload["content_type"], "image/png")
        self.put.assert_called_once_with("https://cos.qq.example/upload?signature=private", self.data)
        self.assertEqual(self.requests[1][2]["json"], {"upload_id": "upload-1", "md5": self.md5})
        await self.materials.cleanup(self.api, image_id)
        self.assertEqual(self.requests[-1][:2], ("DELETE", "/v2/media-images/image-1/delete"))
        self.assertEqual(self.materials.pending_delete, set())

    async def test_invalid_image_never_calls_network(self):
        for data in (b"", b"not a png", b"a" * (10 * 1024 * 1024 + 1)):
            with self.subTest(size=len(data)), self.assertRaises((ValueError, OSError)):
                await self.materials.upload(self.api, data)
        self.assertEqual(self.requests, [])
        self.put.assert_not_called()

    async def test_missing_prepare_fields_fails_without_put(self):
        self.responses["/v2/media-images/prepare"] = {"upload_id": "test"}
        with self.assertRaisesRegex(ValueError, "prepare"):
            await self.materials.upload(self.api, self.data)
        self.put.assert_not_called()

    async def test_etag_mismatch_does_not_complete(self):
        self.put.return_value = "f" * 32
        with self.assertRaisesRegex(ValueError, "MD5"):
            await self.materials.upload(self.api, self.data)
        self.assertEqual(len(self.requests), 1)

    async def test_bad_material_reference_is_rejected_and_deleted(self):
        self.responses["/v2/media-images/complete"] = {"image_id": "image-1", "url": "https://wrong.invalid/image"}
        with self.assertRaisesRegex(ValueError, "complete"):
            await self.materials.upload(self.api, self.data)
        self.assertEqual(self.requests[-1][0], "DELETE")
        self.assertEqual(self.materials.pending_delete, set())

    async def test_cleanup_failure_is_retried_on_next_upload(self):
        await self.materials.upload(self.api, self.data)
        self.responses["/v2/media-images/image-1/delete"] = RuntimeError("delete denied")
        with self.assertLogs("astrbot_plugin_monopoly.qqmedia", level="WARNING"):
            await self.materials.cleanup(self.api)
        self.assertEqual(self.materials.pending_delete, {"image-1"})
        del self.responses["/v2/media-images/image-1/delete"]
        self.requests.clear()
        await self.materials.upload(self.api, self.data)
        self.assertEqual(self.requests[0][0], "DELETE")

    async def test_api_errors_or_empty_response_are_explicit(self):
        for result in (None, {"code": 40035007, "message": "limit"}):
            self.responses["/v2/media-images/prepare"] = result
            with self.subTest(result=result), self.assertRaises(RuntimeError):
                await self.materials.upload(self.api, self.data)


class PresignedTransportTests(unittest.TestCase):
    def test_binary_put_content_type_etag_and_no_authorization(self):
        response = MagicMock(status=200, headers={"ETag": '"' + "a" * 32 + '"'})
        response.__enter__.return_value = response
        with patch("astrbot_plugin_monopoly.qqmedia.urllib.request.build_opener") as factory:
            factory.return_value.open.return_value = response
            result = _put_image("https://cos.qq.example/put?signature=secret", b"raw-bytes")
            request = factory.return_value.open.call_args.args[0]
            self.assertEqual(request.method, "PUT")
            self.assertEqual(request.data, b"raw-bytes")
            self.assertEqual(request.get_header("Content-type"), "image/png")
            self.assertIsNone(request.get_header("Authorization"))
            self.assertEqual(result, "a" * 32)

    def test_failure_does_not_echo_signed_url(self):
        url = "https://cos.qq.example/put?signature=private-secret"
        with patch("astrbot_plugin_monopoly.qqmedia.urllib.request.build_opener") as factory:
            factory.return_value.open.side_effect = urllib.error.HTTPError(url, 403, "forbidden", {}, None)
            with self.assertRaisesRegex(RuntimeError, "HTTP 403") as error:
                _put_image(url, b"bytes")
            self.assertNotIn("private-secret", str(error.exception))

    def test_missing_etag_or_non_https_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            _put_image("http://cos.qq.example/put", b"bytes")
        response = MagicMock(status=200, headers={})
        response.__enter__.return_value = response
        with patch("astrbot_plugin_monopoly.qqmedia.urllib.request.build_opener") as factory:
            factory.return_value.open.return_value = response
            with self.assertRaisesRegex(ValueError, "ETag"):
                _put_image("https://cos.qq.example/put", b"bytes")
