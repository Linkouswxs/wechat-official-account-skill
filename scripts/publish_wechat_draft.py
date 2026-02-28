#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv


API_BASE = "https://api.weixin.qq.com"
PLACEHOLDER_PATTERN = re.compile(r"\{\{img:(.+?)\}\}")


class WechatApiError(RuntimeError):
    pass


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Publish a WeChat Official Account draft using appid/secret."
    )
    parser.add_argument("--title", required=True, help="Article title")
    parser.add_argument("--content-file", help="UTF-8 HTML file path")
    parser.add_argument("--content-html", help="Inline HTML content")
    parser.add_argument("--thumb-image", help="Cover image path/url/data-uri")
    parser.add_argument("--author", help="Article author")
    parser.add_argument("--digest", help="Article digest")
    parser.add_argument("--content-source-url", help="Original article URL")
    parser.add_argument("--open-comment", type=int, choices=[0, 1], default=0)
    parser.add_argument("--fans-only-comment", type=int, choices=[0, 1], default=0)
    parser.add_argument(
        "--assets-dir",
        default=".",
        help="Base folder for placeholder image relative paths",
    )
    parser.add_argument(
        "--dotenv-path",
        default=".env",
        help="dotenv file path (default: .env)",
    )
    parser.add_argument("--timeout", type=int, default=30, help="HTTP timeout seconds")
    parser.add_argument("--output-json", help="Write result JSON to file")

    args = parser.parse_args()
    if bool(args.content_file) == bool(args.content_html):
        parser.error("Provide exactly one of --content-file or --content-html.")
    return args


def require_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(f"Missing required env var: {name}")
    return value


def check_wechat_response(payload: Dict[str, Any], action: str) -> None:
    errcode = payload.get("errcode", 0)
    if errcode:
        errmsg = payload.get("errmsg", "")
        raise WechatApiError(f"{action} failed: errcode={errcode}, errmsg={errmsg}")


def get_access_token(appid: str, secret: str, timeout: int) -> str:
    url = f"{API_BASE}/cgi-bin/token"
    params = {
        "grant_type": "client_credential",
        "appid": appid,
        "secret": secret,
    }
    response = requests.get(url, params=params, timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    check_wechat_response(payload, "get_access_token")
    token = payload.get("access_token")
    if not token:
        raise WechatApiError("get_access_token failed: missing access_token in response")
    return token


def is_http_url(value: str) -> bool:
    return value.startswith("http://") or value.startswith("https://")


def guess_file_name_from_url(url: str) -> str:
    path = urlparse(url).path
    name = Path(path).name
    if name:
        return name
    return "image.jpg"


def decode_data_uri(data_uri: str) -> Tuple[str, bytes]:
    if "," not in data_uri:
        raise ValueError("Invalid data URI image.")
    header, encoded = data_uri.split(",", 1)
    if ";base64" not in header:
        raise ValueError("Only base64 data URI is supported.")
    mime = "image/jpeg"
    if header.startswith("data:"):
        mime = header[5:].split(";")[0] or mime
    ext = mimetypes.guess_extension(mime) or ".jpg"
    content = base64.b64decode(encoded)
    return f"image{ext}", content


def resolve_source(source: str, assets_dir: Path) -> str:
    if source.startswith("data:") or is_http_url(source):
        return source
    src_path = Path(source)
    if src_path.is_absolute():
        return str(src_path)
    return str((assets_dir / src_path).resolve())


def read_image(source: str, timeout: int) -> Tuple[str, bytes, str]:
    if source.startswith("data:"):
        filename, content = decode_data_uri(source)
    elif is_http_url(source):
        response = requests.get(source, timeout=timeout)
        response.raise_for_status()
        filename = guess_file_name_from_url(source)
        content = response.content
    else:
        path = Path(source)
        if not path.exists():
            raise FileNotFoundError(f"Image not found: {path}")
        filename = path.name
        content = path.read_bytes()

    mime, _ = mimetypes.guess_type(filename)
    if not mime:
        mime = "application/octet-stream"
    return filename, content, mime


def upload_permanent_image(access_token: str, source: str, timeout: int) -> Dict[str, Any]:
    url = f"{API_BASE}/cgi-bin/material/add_material"
    params = {"access_token": access_token, "type": "image"}
    filename, content, mime = read_image(source, timeout=timeout)
    files = {"media": (filename, content, mime)}
    response = requests.post(url, params=params, files=files, timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    check_wechat_response(payload, "upload_permanent_image")
    media_id = payload.get("media_id")
    if not media_id:
        raise WechatApiError("upload_permanent_image failed: missing media_id")
    return payload


def upload_content_image(access_token: str, source: str, timeout: int) -> str:
    url = f"{API_BASE}/cgi-bin/media/uploadimg"
    params = {"access_token": access_token}
    filename, content, mime = read_image(source, timeout=timeout)
    files = {"media": (filename, content, mime)}
    response = requests.post(url, params=params, files=files, timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    check_wechat_response(payload, "upload_content_image")
    image_url = payload.get("url")
    if not image_url:
        raise WechatApiError("upload_content_image failed: missing url")
    return image_url


def replace_placeholders(
    html: str, access_token: str, assets_dir: Path, timeout: int
) -> Tuple[str, Dict[str, str]]:
    uploaded: Dict[str, str] = {}

    def _replace(match: re.Match[str]) -> str:
        raw_source = match.group(1).strip()
        resolved_source = resolve_source(raw_source, assets_dir)
        if raw_source not in uploaded:
            uploaded[raw_source] = upload_content_image(
                access_token=access_token,
                source=resolved_source,
                timeout=timeout,
            )
        return uploaded[raw_source]

    replaced_html = PLACEHOLDER_PATTERN.sub(_replace, html)
    return replaced_html, uploaded


def build_article_payload(
    args: argparse.Namespace, html_content: str, thumb_media_id: Optional[str]
) -> Dict[str, Any]:
    article: Dict[str, Any] = {
        "title": args.title,
        "content": html_content,
    }
    if thumb_media_id:
        article["thumb_media_id"] = thumb_media_id
    if args.author:
        article["author"] = args.author
    if args.digest:
        article["digest"] = args.digest
    if args.content_source_url:
        article["content_source_url"] = args.content_source_url
    article["need_open_comment"] = args.open_comment
    article["only_fans_can_comment"] = args.fans_only_comment
    return article


def add_draft(access_token: str, article: Dict[str, Any], timeout: int) -> Dict[str, Any]:
    url = f"{API_BASE}/cgi-bin/draft/add"
    params = {"access_token": access_token}
    body = {"articles": [article]}
    response = requests.post(
        url,
        params=params,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    check_wechat_response(payload, "add_draft")
    media_id = payload.get("media_id")
    if not media_id:
        raise WechatApiError("add_draft failed: missing media_id")
    return payload


def load_html(args: argparse.Namespace) -> str:
    if args.content_file:
        path = Path(args.content_file)
        if not path.exists():
            raise FileNotFoundError(f"Content file not found: {path}")
        return path.read_text(encoding="utf-8")
    return args.content_html


def main() -> int:
    args = parse_args()
    load_dotenv(args.dotenv_path)

    try:
        appid = require_env("WECHAT_APP_ID")
        secret = require_env("WECHAT_APP_SECRET")
        html_content = load_html(args)
        assets_dir = Path(args.assets_dir).resolve()

        access_token = get_access_token(appid, secret, timeout=args.timeout)
        replaced_html, uploaded_images = replace_placeholders(
            html=html_content,
            access_token=access_token,
            assets_dir=assets_dir,
            timeout=args.timeout,
        )

        thumb_media_id: Optional[str] = None
        thumb_upload_payload: Optional[Dict[str, Any]] = None
        if args.thumb_image:
            thumb_source = resolve_source(args.thumb_image, assets_dir)
            thumb_upload_payload = upload_permanent_image(
                access_token=access_token,
                source=thumb_source,
                timeout=args.timeout,
            )
            thumb_media_id = thumb_upload_payload.get("media_id")

        article = build_article_payload(
            args=args,
            html_content=replaced_html,
            thumb_media_id=thumb_media_id,
        )
        draft_payload = add_draft(
            access_token=access_token,
            article=article,
            timeout=args.timeout,
        )

        result = {
            "ok": True,
            "media_id": draft_payload.get("media_id"),
            "uploaded_content_images": uploaded_images,
            "thumb_media_id": thumb_media_id,
            "thumb_upload_result": thumb_upload_payload,
            "draft_api_result": draft_payload,
        }
        output = json.dumps(result, ensure_ascii=False, indent=2)
        print(output)
        if args.output_json:
            Path(args.output_json).write_text(output + "\n", encoding="utf-8")
        return 0
    except Exception as exc:
        result = {"ok": False, "error": str(exc)}
        print(json.dumps(result, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

