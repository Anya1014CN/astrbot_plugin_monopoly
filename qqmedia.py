"""QQ Markdown material upload; no public image host or additional dependencies."""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from PIL import Image

LOG = logging.getLogger(__name__)
MAX_IMAGE_BYTES = 10 * 1024 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _put_image(url: str, data: bytes) -> str:
    """PUT raw bytes without forwarding the bot's Authorization header."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        raise ValueError("QQ 图片素材上传地址不是有效 HTTPS 地址")
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "image/png"}, method="PUT")
    try:
        with urllib.request.build_opener(_NoRedirect()).open(request, timeout=20) as response:
            if response.status not in {200, 201, 204}:
                raise RuntimeError(f"QQ 图片素材直传失败：HTTP {response.status}")
            etag = response.headers.get("ETag", "").strip('"').lower()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"QQ 图片素材直传失败：HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        # Presigned URLs contain credentials; never include the URL in group errors.
        raise RuntimeError(f"QQ 图片素材直传失败：{type(exc).__name__}") from None
    if not re.fullmatch(r"[a-f0-9]{32}", etag):
        raise ValueError("QQ 图片素材直传未返回有效的 ETag")
    return etag


class MarkdownMaterials:
    def __init__(self) -> None:
        self.pending_delete: set[str] = set()

    @staticmethod
    async def _request(api: Any, method: str, path: str, payload: dict | None = None) -> dict:
        from botpy.http import Route

        http = getattr(api, "_http", None)
        if http is None:
            raise RuntimeError("QQ SDK 缺少素材接口所需的 HTTP 客户端，请升级 AstrBot")
        route = Route(method, path)
        # New material endpoints use the unified domain; do not mutate SDK globals.
        route.DOMAIN = "api.bot.qq.com"
        kwargs = {"json": payload} if payload is not None else {}
        result = await asyncio.wait_for(http.request(route, **kwargs), timeout=20)
        if not isinstance(result, dict):
            raise RuntimeError("QQ 图片素材接口未返回有效响应")
        if result.get("code", 0) != 0:
            raise RuntimeError(f"QQ 图片素材接口错误 {result.get('code')}：{result.get('message', '')}")
        return result

    async def upload(self, api: Any, data: bytes) -> tuple[str, str, int, int]:
        if not data or len(data) > MAX_IMAGE_BYTES:
            raise ValueError("QQ Markdown 图片须非空且不超过 10MB")
        with Image.open(io.BytesIO(data)) as image:
            if image.format != "PNG":
                raise ValueError("QQ Markdown 图片须为实际的 PNG 图片")
            width, height = image.size
            image.verify()
        await self.cleanup(api)
        digest = hashlib.md5(data).hexdigest()
        prepared = await self._request(api, "POST", "/v2/media-images/prepare", {
            "file_name": f"monopoly-{digest}.png", "file_size": len(data),
            "content_type": "image/png", "md5": digest,
            "sha1": hashlib.sha1(data).hexdigest(),
        })
        upload_id, url = prepared.get("upload_id"), prepared.get("presigned_url")
        if not isinstance(upload_id, str) or not upload_id or not isinstance(url, str) or not url:
            raise ValueError("QQ 素材 prepare 响应缺少 upload_id 或 presigned_url")
        etag = await asyncio.to_thread(_put_image, url, data)
        if etag != digest:
            raise ValueError("QQ 图片直传的 ETag 与本地 MD5 不一致")
        complete = await self._request(api, "POST", "/v2/media-images/complete", {
            "upload_id": upload_id, "md5": etag,
        })
        image_id, reference = complete.get("image_id"), complete.get("url")
        if isinstance(image_id, str) and image_id:
            self.pending_delete.add(image_id)
        if (not isinstance(image_id, str) or not image_id or not isinstance(reference, str)
                or not re.fullmatch(r"qqbot-media://image/v1/[A-Za-z0-9_.~-]+", reference)):
            await self.cleanup(api)
            raise ValueError("QQ 素材 complete 响应缺少有效 image_id 或 qqbot-media 引用")
        return image_id, reference, width, height

    async def cleanup(self, api: Any, image_id: str | None = None) -> None:
        ids = [image_id] if image_id else list(self.pending_delete)[:5]
        for current in ids:
            if current not in self.pending_delete:
                continue
            try:
                path_id = urllib.parse.quote(current, safe="")
                await self._request(api, "DELETE", f"/v2/media-images/{path_id}/delete")
            except Exception:
                # Successful sends are already transferred by QQ. Retry failed cleanup next upload.
                LOG.warning("QQ Monopoly material cleanup failed; will retry next upload", exc_info=True)
            else:
                self.pending_delete.discard(current)
