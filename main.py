
import html
import os
import re
import sys
import json
import time
import uuid
import asyncio
import logging
import tempfile
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

import requests
from dotenv import load_dotenv
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# ==================================================
# CONFIGURATION
# ==================================================

if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))

load_dotenv(os.path.join(APP_DIR, ".env"))

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

FACEBOOK_PAGE_ID = os.getenv("FACEBOOK_PAGE_ID")
FACEBOOK_PAGE_ACCESS_TOKEN = os.getenv(
    "FACEBOOK_PAGE_ACCESS_TOKEN"
)

INSTAGRAM_ACCOUNT_ID = os.getenv("INSTAGRAM_ACCOUNT_ID")

GRAPH_API_VERSION = os.getenv(
    "GRAPH_API_VERSION", "v27.0"
)

GRAPH_URL = (
    f"https://graph.facebook.com/{GRAPH_API_VERSION}"
)

TIKTOK_CLIENT_KEY = os.getenv("TIKTOK_CLIENT_KEY")
TIKTOK_CLIENT_SECRET = os.getenv("TIKTOK_CLIENT_SECRET")
TIKTOK_REFRESH_TOKEN = os.getenv("TIKTOK_REFRESH_TOKEN")
TIKTOK_ACCESS_TOKEN = os.getenv("TIKTOK_ACCESS_TOKEN")
TIKTOK_PRIVACY_LEVEL = os.getenv("TIKTOK_PRIVACY_LEVEL", "SELF_ONLY")
TIKTOK_POST_MODE = os.getenv("TIKTOK_POST_MODE", "direct").lower()
TIKTOK_SITE_VERIFICATION = os.getenv("TIKTOK_SITE_VERIFICATION", "").strip()
PUBLIC_BASE_URL = (
    os.getenv("PUBLIC_BASE_URL")
    or os.getenv("RENDER_EXTERNAL_URL")
    or ""
).rstrip("/")

TIKTOK_API_URL = "https://open.tiktokapis.com/v2"

TIMEOUT = 60

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger("social-publisher")


# ==================================================
# VALIDATION
# ==================================================

def validate_config():
    required = {
        "TELEGRAM_TOKEN": TELEGRAM_TOKEN,
        "TELEGRAM_CHAT_ID": TELEGRAM_CHAT_ID,
        "FACEBOOK_PAGE_ID": FACEBOOK_PAGE_ID,
        "FACEBOOK_PAGE_ACCESS_TOKEN":
            FACEBOOK_PAGE_ACCESS_TOKEN,
        "INSTAGRAM_ACCOUNT_ID": INSTAGRAM_ACCOUNT_ID,
    }

    missing = [
        key for key, value in required.items()
        if not value
    ]

    if missing:
        raise RuntimeError(
            "Configuration manquante : "
            + ", ".join(missing)
        )


# ==================================================
# META GRAPH API
# ==================================================

META_API_MIN_INTERVAL = 2.0
PUBLISH_STEP_DELAY = 3.0
RETRY_DELAYS_SECONDS = (900, 1800, 3600)  # 15m, 30m, 60m
_META_RATE_LIMIT_CODES = {4, 17, 32, 613}

META_ERROR_LOG_PATH = os.path.join(
    APP_DIR,
    "meta_errors.jsonl"
)

_meta_lock = threading.Lock()
_last_meta_call_ts = 0.0


class MetaAPIError(RuntimeError):
    """Structured Meta Graph API error carrying code and fbtrace_id."""

    def __init__(self, details):
        self.details = details
        self.code = details.get("code")
        self.subcode = details.get("subcode")
        self.fbtrace_id = details.get("fbtrace_id")
        super().__init__(json.dumps(details, ensure_ascii=False))

    @property
    def is_rate_limit(self):
        return (
            self.code in _META_RATE_LIMIT_CODES
            or self.details.get("http_status") == 429
        )


def _record_meta_error(details):
    """Persist Meta API error and fbtrace_id to meta_errors.jsonl."""
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        **details,
    }
    try:
        with open(META_ERROR_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as exc:
        logger.warning("Failed to write %s: %s", META_ERROR_LOG_PATH, exc)


def _wait_meta_pacing():
    """Ensure sequential Meta API calls spaced by META_API_MIN_INTERVAL."""
    global _last_meta_call_ts
    now = time.monotonic()
    elapsed = now - _last_meta_call_ts
    if elapsed < META_API_MIN_INTERVAL:
        time.sleep(META_API_MIN_INTERVAL - elapsed)
    _last_meta_call_ts = time.monotonic()


def _handle_meta_response(endpoint, response):
    """Parse Meta Graph API response and raise MetaAPIError on failure."""
    try:
        result = response.json()
    except ValueError:
        raise RuntimeError(
            f"Réponse Meta invalide : "
            f"HTTP {response.status_code} "
            f"{response.text[:1000]}"
        )

    if not response.ok or "error" in result:

        error = result.get("error", {})

        details = {
            "endpoint": endpoint,
            "http_status": response.status_code,
            "message": error.get("message"),
            "type": error.get("type"),
            "code": error.get("code"),
            "subcode": error.get("error_subcode"),
            "user_title": error.get("error_user_title"),
            "user_message": error.get("error_user_msg"),
            "fbtrace_id": error.get("fbtrace_id"),
        }

        _record_meta_error(details)

        logger.error(
            "Meta API error (code=%s, fbtrace_id=%s): %s",
            details["code"],
            details["fbtrace_id"],
            json.dumps(details, ensure_ascii=False),
        )

        raise MetaAPIError(details)

    return result


def get_app_usage_max_pct():
    """Check current X-App-Usage percentage before retrying after code 4."""
    url = f"{GRAPH_URL}/{FACEBOOK_PAGE_ID}"
    params = {
        "fields": "id",
        "access_token": FACEBOOK_PAGE_ACCESS_TOKEN,
    }
    with _meta_lock:
        _wait_meta_pacing()
        response = requests.get(url, params=params, timeout=TIMEOUT)

    usage_raw = response.headers.get("x-app-usage")
    if not usage_raw:
        return 0
    try:
        usage = json.loads(usage_raw)
        return max(
            usage.get("call_count", 0),
            usage.get("total_cputime", 0),
            usage.get("total_time", 0),
        )
    except ValueError:
        return 0


def meta_get(endpoint, params=None):

    url = f"{GRAPH_URL}/{endpoint}"

    query = dict(params or {})
    query["access_token"] = FACEBOOK_PAGE_ACCESS_TOKEN

    with _meta_lock:
        _wait_meta_pacing()
        response = requests.get(
            url,
            params=query,
            timeout=TIMEOUT
        )

    return _handle_meta_response(endpoint, response)


def meta_post(endpoint, data=None, files=None):

    url = f"{GRAPH_URL}/{endpoint}"

    payload = dict(data or {})
    payload["access_token"] = FACEBOOK_PAGE_ACCESS_TOKEN

    with _meta_lock:
        _wait_meta_pacing()
        response = requests.post(
            url,
            data=payload,
            files=files,
            timeout=TIMEOUT
        )

    return _handle_meta_response(endpoint, response)


# ==================================================
# FACEBOOK FEED
# ==================================================

def publish_feed(photo_path, caption=None):

    data = {
        "published": "true"
    }

    if caption:
        data["caption"] = caption

    with open(photo_path, "rb") as photo:

        result = meta_post(
            f"{FACEBOOK_PAGE_ID}/photos",
            data=data,
            files={
                "source": photo
            }
        )

    post_id = (
        result.get("post_id")
        or result.get("id")
    )

    if not post_id:
        raise RuntimeError(
            f"Feed : identifiant absent. Réponse : {result}"
        )

    logger.info("Facebook Feed published: %s", post_id)

    return post_id


def publish_feed_album(photo_ids, caption=None):
    """Publish multiple already-uploaded unpublished FB photos as one Feed post."""
    data = {}
    if caption:
        data["message"] = caption

    for idx, photo_id in enumerate(photo_ids):
        data[f"attached_media[{idx}]"] = json.dumps(
            {"media_fbid": photo_id}
        )

    result = meta_post(
        f"{FACEBOOK_PAGE_ID}/feed",
        data=data
    )

    post_id = result.get("id")
    if not post_id:
        raise RuntimeError(
            f"Feed album : identifiant absent. Réponse : {result}"
        )

    logger.info("Facebook Feed album published: %s", post_id)
    return post_id


# ==================================================
# FACEBOOK VIDEO (FEED & STORY)
# ==================================================

def publish_feed_video(video_path, caption=None):
    """Publish a video to the Facebook Page Feed."""
    data = {}
    if caption:
        data["description"] = caption

    with open(video_path, "rb") as video:
        result = meta_post(
            f"{FACEBOOK_PAGE_ID}/videos",
            data=data,
            files={
                "source": video
            }
        )

    video_id = result.get("id")
    if not video_id:
        raise RuntimeError(
            f"FB Video Feed : identifiant absent. Réponse : {result}"
        )

    logger.info("Facebook Video Feed published: %s", video_id)
    return video_id


def publish_facebook_video_story(video_path):
    """Upload and publish a Facebook Page Video Story (3-phase API)."""
    start_res = meta_post(
        f"{FACEBOOK_PAGE_ID}/video_stories",
        data={"upload_phase": "start"},
    )
    video_id = start_res.get("video_id")
    upload_url = start_res.get("upload_url")
    if not video_id or not upload_url:
        raise RuntimeError(
            f"FB Video Story start échoué. Réponse : {start_res}"
        )

    file_size = os.path.getsize(video_path)
    with _meta_lock:
        _wait_meta_pacing()
        with open(video_path, "rb") as video:
            upload_resp = requests.post(
                upload_url,
                headers={
                    "Authorization": f"OAuth {FACEBOOK_PAGE_ACCESS_TOKEN}",
                    "offset": "0",
                    "file_size": str(file_size),
                },
                data=video,
                timeout=max(TIMEOUT, 180),
            )

    if not upload_resp.ok:
        raise RuntimeError(
            f"FB Video Story upload échoué : "
            f"HTTP {upload_resp.status_code} {upload_resp.text[:500]}"
        )

    finish_res = meta_post(
        f"{FACEBOOK_PAGE_ID}/video_stories",
        data={
            "video_id": video_id,
            "upload_phase": "finish",
        },
    )

    story_id = finish_res.get("post_id") or finish_res.get("id") or video_id
    logger.info("Facebook Video Story published: %s", story_id)
    return story_id


# ==================================================
# FACEBOOK STORY - UPLOAD
# ==================================================

def upload_story_photo(photo_path):

    with open(photo_path, "rb") as photo:

        result = meta_post(
            f"{FACEBOOK_PAGE_ID}/photos",
            data={
                "published": "false"
            },
            files={
                "source": photo
            }
        )

    photo_id = result.get("id")

    if not photo_id:
        raise RuntimeError(
            f"Story upload: photo ID absent. {result}"
        )

    logger.info(
        "Unpublished Story photo uploaded: %s",
        photo_id
    )

    return photo_id


# ==================================================
# FACEBOOK STORY - PUBLISH
# ==================================================

def publish_story(photo_id):

    result = meta_post(
        f"{FACEBOOK_PAGE_ID}/photo_stories",
        data={
            "photo_id": photo_id
        }
    )

    story_id = (
        result.get("post_id")
        or result.get("id")
    )

    if not story_id:
        raise RuntimeError(
            f"Story ID absent. Réponse : {result}"
        )

    logger.info(
        "Facebook Story published: %s",
        story_id
    )

    return story_id


# ==================================================
# INSTAGRAM (FEED & STORY)
# ==================================================

def _wait_for_ig_container(creation_id, max_attempts=10, delay=2):
    """Poll Instagram media container until Meta finishes fetching image_url."""
    import time

    for _ in range(max_attempts):
        status_res = meta_get(
            creation_id,
            params={"fields": "status_code"}
        )
        status_code = status_res.get("status_code")

        if status_code == "FINISHED":
            return
        if status_code in ("ERROR", "EXPIRED"):
            raise RuntimeError(
                f"Instagram container {creation_id} failed: {status_res}"
            )

        time.sleep(delay)

    raise RuntimeError(
        f"Instagram container {creation_id} timed out"
    )


def _publish_instagram_media(image_url, media_type=None, caption=None):
    """Create, wait for, and publish an Instagram photo container."""
    data = {"image_url": image_url}

    if media_type:
        data["media_type"] = media_type
    if caption and not media_type:
        data["caption"] = caption

    container = meta_post(
        f"{INSTAGRAM_ACCOUNT_ID}/media",
        data=data
    )

    creation_id = container.get("id")
    if not creation_id:
        raise RuntimeError(
            f"Instagram container ID absent. Réponse : {container}"
        )

    _wait_for_ig_container(creation_id)

    published = meta_post(
        f"{INSTAGRAM_ACCOUNT_ID}/media_publish",
        data={"creation_id": creation_id}
    )

    media_id = published.get("id")
    if not media_id:
        raise RuntimeError(
            f"Instagram media ID absent. Réponse : {published}"
        )

    return media_id


def publish_instagram_feed(image_url, caption=None):
    media_id = _publish_instagram_media(
        image_url,
        caption=caption
    )
    logger.info("Instagram Feed published: %s", media_id)
    return media_id


def publish_instagram_story(image_url):
    story_id = _publish_instagram_media(
        image_url,
        media_type="STORIES"
    )
    logger.info("Instagram Story published: %s", story_id)
    return story_id


def publish_instagram_video_feed(video_url, caption=None):
    """Publish a video as an Instagram Reel (Feed)."""
    data = {
        "media_type": "REELS",
        "video_url": video_url,
    }
    if caption:
        data["caption"] = caption

    container = meta_post(
        f"{INSTAGRAM_ACCOUNT_ID}/media",
        data=data,
    )
    creation_id = container.get("id")
    if not creation_id:
        raise RuntimeError(
            f"IG Reel container ID absent. Réponse : {container}"
        )

    _wait_for_ig_container(creation_id, max_attempts=36, delay=5)

    published = meta_post(
        f"{INSTAGRAM_ACCOUNT_ID}/media_publish",
        data={"creation_id": creation_id},
    )
    media_id = published.get("id")
    if not media_id:
        raise RuntimeError(
            f"IG Reel media ID absent. Réponse : {published}"
        )

    logger.info("Instagram Reel published: %s", media_id)
    return media_id


def publish_instagram_video_story(video_url):
    """Publish a video as an Instagram Story."""
    container = meta_post(
        f"{INSTAGRAM_ACCOUNT_ID}/media",
        data={
            "media_type": "STORIES",
            "video_url": video_url,
        },
    )
    creation_id = container.get("id")
    if not creation_id:
        raise RuntimeError(
            f"IG Video Story container ID absent. Réponse : {container}"
        )

    _wait_for_ig_container(creation_id, max_attempts=36, delay=5)

    published = meta_post(
        f"{INSTAGRAM_ACCOUNT_ID}/media_publish",
        data={"creation_id": creation_id},
    )
    story_id = published.get("id")
    if not story_id:
        raise RuntimeError(
            f"IG Video Story media ID absent. Réponse : {published}"
        )

    logger.info("Instagram Video Story published: %s", story_id)
    return story_id


def _create_ig_carousel_item(media_url, is_video=False):
    if is_video:
        data = {
            "media_type": "VIDEO",
            "video_url": media_url,
            "is_carousel_item": "true",
        }
        max_attempts, delay = 36, 5
    else:
        data = {
            "image_url": media_url,
            "is_carousel_item": "true",
        }
        max_attempts, delay = 10, 2

    container = meta_post(
        f"{INSTAGRAM_ACCOUNT_ID}/media",
        data=data
    )
    creation_id = container.get("id")
    if not creation_id:
        raise RuntimeError(
            f"IG carousel item ID absent. Réponse : {container}"
        )
    _wait_for_ig_container(creation_id, max_attempts=max_attempts, delay=delay)
    return creation_id


def publish_instagram_carousel(media_items, caption=None):
    """Publish up to 10 images/videos as a single Instagram Carousel post."""
    child_ids = []
    for item in media_items[:10]:
        if isinstance(item, tuple):
            url, is_video = item
        else:
            url, is_video = item, False
        child_ids.append(_create_ig_carousel_item(url, is_video=is_video))

    data = {
        "media_type": "CAROUSEL",
        "children": ",".join(child_ids),
    }
    if caption:
        data["caption"] = caption

    container = meta_post(
        f"{INSTAGRAM_ACCOUNT_ID}/media",
        data=data
    )

    carousel_id = container.get("id")
    if not carousel_id:
        raise RuntimeError(
            f"IG carousel ID absent. Réponse : {container}"
        )

    _wait_for_ig_container(carousel_id)

    published = meta_post(
        f"{INSTAGRAM_ACCOUNT_ID}/media_publish",
        data={"creation_id": carousel_id}
    )

    media_id = published.get("id")
    if not media_id:
        raise RuntimeError(
            f"IG carousel media ID absent. Réponse : {published}"
        )

    logger.info("Instagram Carousel published: %s", media_id)
    return media_id


# ==================================================
# TIKTOK CONTENT POSTING API (V2)
# ==================================================

_tiktok_lock = threading.Lock()
_tiktok_hosted_photos = {}
_tiktok_token_state = {
    "access_token": TIKTOK_ACCESS_TOKEN,
    "refresh_token": TIKTOK_REFRESH_TOKEN,
    "expires_at": 0.0,
}


def is_tiktok_configured():
    return bool(
        _tiktok_token_state.get("access_token")
        or (
            TIKTOK_CLIENT_KEY
            and TIKTOK_CLIENT_SECRET
            and (_tiktok_token_state.get("refresh_token") or TIKTOK_REFRESH_TOKEN)
        )
        or TIKTOK_ACCESS_TOKEN
    )


def _refresh_tiktok_token():
    """Exchange TIKTOK_REFRESH_TOKEN for a fresh 24h access_token."""
    refresh_tok = _tiktok_token_state["refresh_token"] or TIKTOK_REFRESH_TOKEN
    if not (TIKTOK_CLIENT_KEY and TIKTOK_CLIENT_SECRET and refresh_tok):
        raise RuntimeError(
            "Configuration TikTok incomplète : TIKTOK_CLIENT_KEY, "
            "TIKTOK_CLIENT_SECRET et TIKTOK_REFRESH_TOKEN requis."
        )

    resp = requests.post(
        f"{TIKTOK_API_URL}/oauth/token/",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data={
            "client_key": TIKTOK_CLIENT_KEY,
            "client_secret": TIKTOK_CLIENT_SECRET,
            "grant_type": "refresh_token",
            "refresh_token": refresh_tok,
        },
        timeout=TIMEOUT,
    )
    try:
        payload = resp.json()
    except ValueError:
        raise RuntimeError(
            f"Réponse TikTok OAuth invalide : HTTP {resp.status_code} {resp.text[:500]}"
        )

    if not resp.ok or "access_token" not in payload:
        raise RuntimeError(
            f"Échec refresh token TikTok : {json.dumps(payload, ensure_ascii=False)}"
        )

    _tiktok_token_state["access_token"] = payload["access_token"]
    expires_in = int(payload.get("expires_in", 86400))
    _tiktok_token_state["expires_at"] = time.monotonic() + max(60, expires_in - 120)
    if payload.get("refresh_token") and payload["refresh_token"] != refresh_tok:
        _tiktok_token_state["refresh_token"] = payload["refresh_token"]
        logger.info("TikTok refresh_token rotated by API")

    return _tiktok_token_state["access_token"]


def _get_tiktok_access_token(force_refresh=False):
    with _tiktok_lock:
        tok = _tiktok_token_state["access_token"]
        exp = _tiktok_token_state["expires_at"]
        if (
            not force_refresh
            and tok
            and (exp == 0.0 or time.monotonic() < exp)
        ):
            return tok
        return _refresh_tiktok_token()


def _tiktok_post(endpoint, json_body):
    """POST to TikTok v2 API with automatic token refresh on 401."""
    for attempt in range(2):
        token = _get_tiktok_access_token(force_refresh=(attempt == 1))
        resp = requests.post(
            f"{TIKTOK_API_URL}/{endpoint.lstrip('/')}",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json; charset=UTF-8",
            },
            json=json_body,
            timeout=TIMEOUT,
        )
        if resp.status_code == 401 and attempt == 0 and TIKTOK_REFRESH_TOKEN:
            continue
        try:
            result = resp.json()
        except ValueError:
            raise RuntimeError(
                f"Réponse TikTok invalide : HTTP {resp.status_code} {resp.text[:500]}"
            )
        err = result.get("error") or {}
        if not resp.ok or (err.get("code") and err.get("code") != "ok"):
            raise RuntimeError(
                f"TikTok API error ({err.get('code')}): {err.get('message') or result}"
            )
        return result.get("data") or {}
    raise RuntimeError("TikTok authentication failed")


def _wait_tiktok_publish(publish_id, max_attempts=30, delay=3):
    """Poll TikTok publish status until completion or failure."""
    for _ in range(max_attempts):
        data = _tiktok_post(
            "post/publish/status/fetch/",
            {"publish_id": publish_id},
        )
        status = data.get("status")
        if status in ("PUBLISH_COMPLETE", "SEND_TO_USER_INBOX"):
            return status
        if status == "FAILED":
            raise RuntimeError(
                f"TikTok publish failed ({publish_id}): {data.get('fail_reason') or data}"
            )
        time.sleep(delay)
    raise RuntimeError(f"TikTok publish {publish_id} timed out")


def publish_tiktok_video(video_path, caption=None):
    """Upload and publish a video to TikTok via Content Posting API v2."""
    file_size = os.path.getsize(video_path)
    endpoint = (
        "post/publish/inbox/video/init/"
        if TIKTOK_POST_MODE == "inbox"
        else "post/publish/video/init/"
    )
    body = {
        "source_info": {
            "source": "FILE_UPLOAD",
            "video_size": file_size,
            "chunk_size": file_size,
            "total_chunk_count": 1,
        }
    }
    if TIKTOK_POST_MODE != "inbox":
        body["post_info"] = {
            "title": (caption or "")[:2200],
            "privacy_level": TIKTOK_PRIVACY_LEVEL,
            "disable_duet": False,
            "disable_comment": False,
            "disable_stitch": False,
        }

    init_data = _tiktok_post(endpoint, body)
    publish_id = init_data.get("publish_id")
    upload_url = init_data.get("upload_url")
    if not publish_id or not upload_url:
        raise RuntimeError(f"TikTok video init incomplet : {init_data}")

    with open(video_path, "rb") as video:
        put_resp = requests.put(
            upload_url,
            headers={
                "Content-Type": "video/mp4",
                "Content-Length": str(file_size),
                "Content-Range": f"bytes 0-{file_size - 1}/{file_size}",
            },
            data=video,
            timeout=max(TIMEOUT, 180),
        )
    if not put_resp.ok:
        raise RuntimeError(
            f"TikTok video upload échoué : HTTP {put_resp.status_code} {put_resp.text[:500]}"
        )

    final_status = _wait_tiktok_publish(publish_id)
    logger.info("TikTok Video published (%s): %s", final_status, publish_id)
    return f"{publish_id} ({final_status})"


def publish_tiktok_photos(photo_urls, caption=None):
    """Publish 1 or more photos to TikTok Photo Mode via PULL_FROM_URL."""
    post_mode = "MEDIA_UPLOAD" if TIKTOK_POST_MODE == "inbox" else "DIRECT_POST"
    text = (caption or "").strip()
    body = {
        "post_info": {
            "title": text[:90],
            "description": text[:4000],
            "privacy_level": TIKTOK_PRIVACY_LEVEL,
            "disable_comment": False,
            "auto_add_music": True,
        },
        "source_info": {
            "source": "PULL_FROM_URL",
            "photo_cover_index": 0,
            "photo_images": photo_urls[:35],
        },
        "post_mode": post_mode,
        "media_type": "PHOTO",
    }

    init_data = _tiktok_post("post/publish/content/init/", body)
    publish_id = init_data.get("publish_id")
    if not publish_id:
        raise RuntimeError(f"TikTok photo init incomplet : {init_data}")

    final_status = _wait_tiktok_publish(publish_id)
    logger.info("TikTok Photos published (%s): %s", final_status, publish_id)
    return f"{publish_id} ({final_status})"


def publish_tiktok_photos_from_paths(photo_paths, fallback_urls, caption=None):
    """Host photos temporarily on PUBLIC_BASE_URL/media/ so TikTok PULL_FROM_URL passes domain verification."""
    if not PUBLIC_BASE_URL:
        return publish_tiktok_photos(fallback_urls, caption=caption)

    tokens = []
    urls = []
    try:
        for path in photo_paths[:35]:
            token = f"{uuid.uuid4().hex}.jpg"
            with open(path, "rb") as f:
                data = f.read()
            with _tiktok_lock:
                _tiktok_hosted_photos[token] = data
            tokens.append(token)
            urls.append(f"{PUBLIC_BASE_URL}/media/{token}")
        return publish_tiktok_photos(urls, caption=caption)
    finally:
        with _tiktok_lock:
            for token in tokens:
                _tiktok_hosted_photos.pop(token, None)


# ==================================================
# TELEGRAM AUTHORIZATION
# ==================================================

def is_authorized(update: Update):

    if not update.effective_chat:
        return False

    return (
        str(update.effective_chat.id)
        == str(TELEGRAM_CHAT_ID)
    )


# ==================================================
# TELEGRAM START
# ==================================================

async def start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_authorized(update):
        return

    await update.message.reply_text(
        "🚀 Social Publisher V1 actif !\n\n"
        "Envoie une ou plusieurs photos ou vidéos pour publier sur :\n"
        "📘 Facebook (Feed & Story)\n"
        "📸 Instagram (Feed & Story)\n"
        "🎵 TikTok (Vidéo & Photos)\n\n"
        "📝 Tu peux ajouter un texte en légende du média "
        "ou l'envoyer par message juste après."
    )


# ==================================================
# TELEGRAM PHOTO HANDLER
# ==================================================

MEDIA_GROUP_WAIT_SECONDS = 1.8
_publish_lock = None
_media_groups = {}
_media_group_tasks = {}
_pending_batches = {}
_active_caption_batch = {}
_retry_tasks = {}


def _get_publish_lock():
    global _publish_lock
    if _publish_lock is None:
        _publish_lock = asyncio.Lock()
    return _publish_lock


def _render_padded_canvas(img, target_size):
    """Fit img inside target_size over a blurred, darkened background."""
    bg = ImageOps.fit(
        img,
        target_size,
        method=Image.Resampling.LANCZOS
    )
    bg = bg.filter(ImageFilter.GaussianBlur(radius=35))
    bg = ImageEnhance.Brightness(bg).enhance(0.65)

    fg = ImageOps.contain(
        img,
        target_size,
        method=Image.Resampling.LANCZOS
    )

    x = (target_size[0] - fg.width) // 2
    y = (target_size[1] - fg.height) // 2
    bg.paste(fg, (x, y))
    return bg


def _save_temp_jpeg(img):
    with tempfile.NamedTemporaryFile(
        suffix=".jpg",
        delete=False
    ) as temp_file:
        out_path = temp_file.name

    img.save(out_path, format="JPEG", quality=95)
    return out_path


def prepare_feed_image(src_path):
    """Keep original if ratio fits Instagram Feed [0.8, 1.91], else pad."""
    with Image.open(src_path) as raw:
        img = ImageOps.exif_transpose(raw).convert("RGB")
        ratio = img.width / img.height

        if 0.8 <= ratio <= 1.91:
            return src_path, False

        target_size = (1080, 1350) if ratio < 0.8 else (1080, 566)
        canvas = _render_padded_canvas(img, target_size)
        return _save_temp_jpeg(canvas), True


def _load_story_font(size):
    """Load a bold sans-serif TrueType font, falling back to Pillow default."""
    candidates = (
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/Library/Fonts/Arial Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/arial.ttf",
    )
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


_EMOJI_RE = re.compile(
    "(?:"
    "[\U0001F1E6-\U0001F1FF]{2}"  # Regional indicator flags
    "|[#*0-9]\ufe0f?\u20e3"       # Keycaps
    "|(?:[\U0001F300-\U0001FAFF\u2600-\u27BF\u2300-\u23FF\u2B00-\u2BFF\u203C\u2049\u2122\u2139\u2194-\u2199\u21A9-\u21AA\u24C2\u25AA-\u25AB\u25B6\u25C0\u25FB-\u25FE\u2934-\u2935\u3030\u303D\u3297\u3299]"
    "[\U0001F3FB-\U0001F3FF]?\ufe0f?"
    "(?:\u200d[\U0001F300-\U0001FAFF\u2600-\u27BF\u2300-\u23FF\u2B00-\u2BFF][\U0001F3FB-\U0001F3FF]?\ufe0f?)*)"
    ")"
)


def _load_story_emoji_font():
    """Load a color emoji font (sbix/CBDT) at a valid native strike size."""
    candidates = (
        ("/System/Library/Fonts/Apple Color Emoji.ttc", 96),
        ("/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf", 109),
        ("C:/Windows/Fonts/seguiemj.ttf", 96),
    )
    for path, strike_size in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=strike_size), strike_size
            except OSError:
                continue
    return None, 0


def _split_text_and_emojis(text):
    """Split text into [(is_emoji, segment), ...] preserving order."""
    parts = []
    pos = 0
    for match in _EMOJI_RE.finditer(text):
        start, end = match.span()
        if start > pos:
            parts.append((False, text[pos:start]))
        parts.append((True, match.group(0)))
        pos = end
    if pos < len(text):
        parts.append((False, text[pos:]))
    return parts


def _render_emoji_glyph(emoji_str, target_px, emoji_font, strike_size):
    """Render one emoji sequence in color and scale it to target_px height."""
    if not emoji_font:
        return None
    pad = max(16, strike_size // 4)
    canvas_w = strike_size * 2 + pad * 2
    canvas_h = strike_size + pad * 2
    img = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    try:
        d.text((pad, pad), emoji_str, font=emoji_font, embedded_color=True)
    except Exception:
        return None
    bbox = img.getbbox()
    if not bbox:
        return None
    glyph = img.crop(bbox)
    ratio = target_px / max(1, glyph.height)
    new_w = max(1, int(round(glyph.width * ratio)))
    new_h = max(1, int(round(target_px)))
    return glyph.resize((new_w, new_h), Image.Resampling.LANCZOS)


def _measure_mixed_line(draw, line, font, emoji_size, emoji_font, strike_size, emoji_cache):
    """Return total pixel width of a line containing both text and color emojis."""
    if not line:
        return 0
    total_w = 0
    for is_emoji, seg in _split_text_and_emojis(line):
        if is_emoji and emoji_font:
            cache_key = (seg, emoji_size)
            if cache_key not in emoji_cache:
                emoji_cache[cache_key] = _render_emoji_glyph(
                    seg, emoji_size, emoji_font, strike_size
                )
            glyph = emoji_cache[cache_key]
            if glyph is not None:
                total_w += glyph.width + max(2, emoji_size // 14)
                continue
        bbox = draw.textbbox((0, 0), seg, font=font)
        total_w += max(0, int(bbox[2] - bbox[0]))
    return total_w


def _draw_mixed_line(overlay, draw, start_x, top_y, line, font, line_height, emoji_size, emoji_font, strike_size, emoji_cache):
    """Draw a line with normal white text and full-color emoji glyphs."""
    x = start_x
    text_bbox = draw.textbbox((0, 0), "Ay", font=font)
    text_h = text_bbox[3] - text_bbox[1]
    text_y = top_y + (line_height - text_h) // 2 - text_bbox[1]
    emoji_gap = max(2, emoji_size // 14)

    for is_emoji, seg in _split_text_and_emojis(line):
        if is_emoji and emoji_font:
            cache_key = (seg, emoji_size)
            if cache_key not in emoji_cache:
                emoji_cache[cache_key] = _render_emoji_glyph(
                    seg, emoji_size, emoji_font, strike_size
                )
            glyph = emoji_cache[cache_key]
            if glyph is not None:
                ey = top_y + (line_height - glyph.height) // 2
                overlay.alpha_composite(glyph, (int(x), int(ey)))
                x += glyph.width + emoji_gap
                continue
        draw.text((x, text_y), seg, font=font, fill=(0, 0, 0, 255))
        bbox = draw.textbbox((0, 0), seg, font=font)
        x += max(0, int(bbox[2] - bbox[0]))


def _wrap_story_text(draw, text, font, max_width, emoji_size, emoji_font, strike_size, emoji_cache):
    """Wrap text (preserving explicit newlines) so each line fits max_width."""
    lines = []
    for paragraph in text.splitlines():
        paragraph = paragraph.strip()
        if not paragraph:
            lines.append("")
            continue
        words = paragraph.split()
        current = words[0]
        for word in words[1:]:
            candidate = f"{current} {word}"
            cand_w = _measure_mixed_line(
                draw, candidate, font, emoji_size, emoji_font, strike_size, emoji_cache
            )
            if cand_w <= max_width:
                current = candidate
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines


def _draw_story_text_overlay(img, text):
    """Render readable black text + color emojis inside a rounded white banner."""
    clean_text = (text or "").strip()
    if not clean_text:
        return img

    base = img.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    emoji_font, strike_size = _load_story_emoji_font()
    emoji_cache = {}

    scale = base.width / 1080.0
    margin_x = int(70 * scale)
    pad_x = int(38 * scale)
    pad_y = int(28 * scale)
    max_text_width = max(200, base.width - 2 * (margin_x + pad_x))

    chosen_font = None
    chosen_emoji_size = 0
    chosen_lines = []
    chosen_line_height = 0
    for base_size in (54, 46, 40, 34, 28):
        font_px = max(16, int(base_size * scale))
        emoji_px = max(16, int(font_px * 1.05))
        font = _load_story_font(font_px)
        lines = _wrap_story_text(
            draw, clean_text, font, max_text_width,
            emoji_px, emoji_font, strike_size, emoji_cache,
        )
        line_height = int(max(18, base_size * scale) * 1.32)
        total_h = len(lines) * line_height + 2 * pad_y
        chosen_font = font
        chosen_emoji_size = emoji_px
        chosen_lines = lines
        chosen_line_height = line_height
        if total_h <= int(base.height * 0.34):
            break

    line_widths = [
        _measure_mixed_line(
            draw, ln, chosen_font, chosen_emoji_size,
            emoji_font, strike_size, emoji_cache,
        )
        for ln in chosen_lines
    ]
    box_w = min(
        base.width - 2 * margin_x,
        max(line_widths, default=0) + 2 * pad_x,
    )
    box_h = len(chosen_lines) * chosen_line_height + 2 * pad_y

    box_x0 = (base.width - box_w) // 2
    box_y0 = int(base.height * 0.085)  # Safe area below IG/FB Story header bar
    box_x1 = box_x0 + box_w
    box_y1 = box_y0 + box_h

    radius = int(28 * scale)
    draw.rounded_rectangle(
        (box_x0, box_y0, box_x1, box_y1),
        radius=radius,
        fill=(255, 255, 255, 255),
    )

    y = box_y0 + pad_y
    for ln, lw in zip(chosen_lines, line_widths):
        if ln:
            x = (base.width - lw) // 2
            _draw_mixed_line(
                overlay, draw, x, y, ln, chosen_font,
                chosen_line_height, chosen_emoji_size,
                emoji_font, strike_size, emoji_cache,
            )
        y += chosen_line_height

    return Image.alpha_composite(base, overlay).convert("RGB")


def prepare_story_image(src_path, text=None):
    """Keep original if ~9:16 (else pad to 1080x1920), and optionally draw text."""
    clean_text = (text or "").strip()
    with Image.open(src_path) as raw:
        img = ImageOps.exif_transpose(raw).convert("RGB")
        ratio = img.width / img.height

        if abs(ratio - (9 / 16)) <= 0.03:
            if not clean_text:
                return src_path, False
            canvas = _draw_story_text_overlay(img, clean_text)
            return _save_temp_jpeg(canvas), True

        canvas = _render_padded_canvas(img, (1080, 1920))
        if clean_text:
            canvas = _draw_story_text_overlay(canvas, clean_text)
        return _save_temp_jpeg(canvas), True


def get_fb_photo_cdn_url(photo_id):
    """Fetch public Meta CDN URL for an uploaded Facebook photo."""
    info = meta_get(photo_id, params={"fields": "images"})
    images = info.get("images") or []
    if not images or not images[0].get("source"):
        raise RuntimeError(
            f"Impossible de récupérer l'URL CDN pour {photo_id}: {info}"
        )
    return images[0]["source"]


def get_public_url_for_local_image(photo_path):
    """Upload unpublished FB photo and return its CDN URL for Instagram."""
    photo_id = upload_story_photo(photo_path)
    return get_fb_photo_cdn_url(photo_id)


def publish_facebook_story(photo_path):
    """Upload and publish a Facebook Story in one call."""
    story_photo_id = upload_story_photo(photo_path)
    return publish_story(story_photo_id)


def _build_options_keyboard(batch_id, options, has_caption=False):
    def mark(key):
        return "✅" if options[key] else "⬜️"

    text_label = (
        "✏️ Modifier le texte"
        if has_caption
        else "✏️ Ajouter un texte"
    )
    text_row = [
        InlineKeyboardButton(
            text_label,
            callback_data=f"pub:{batch_id}:caption",
        )
    ]
    if has_caption:
        text_row.append(
            InlineKeyboardButton(
                "🗑 Effacer texte",
                callback_data=f"pub:{batch_id}:clear_caption",
            )
        )

    rows = [
        [
            InlineKeyboardButton(
                f"{mark('feed')} Feed",
                callback_data=f"pub:{batch_id}:toggle:feed",
            ),
            InlineKeyboardButton(
                f"{mark('story')} Story",
                callback_data=f"pub:{batch_id}:toggle:story",
            ),
        ],
        [
            InlineKeyboardButton(
                f"{mark('facebook')} Facebook",
                callback_data=f"pub:{batch_id}:toggle:facebook",
            ),
            InlineKeyboardButton(
                f"{mark('instagram')} Instagram",
                callback_data=f"pub:{batch_id}:toggle:instagram",
            ),
            InlineKeyboardButton(
                f"{mark('tiktok')} TikTok",
                callback_data=f"pub:{batch_id}:toggle:tiktok",
            ),
        ],
        text_row,
    ]
    if has_caption and options.get("story"):
        rows.append([
            InlineKeyboardButton(
                f"{mark('story_text')} Afficher le texte sur la Story",
                callback_data=f"pub:{batch_id}:toggle:story_text",
            )
        ])
    rows.append([
        InlineKeyboardButton(
            "🚀 Publier",
            callback_data=f"pub:{batch_id}:go",
        ),
        InlineKeyboardButton(
            "❌ Annuler",
            callback_data=f"pub:{batch_id}:cancel",
        ),
    ])

    return InlineKeyboardMarkup(rows)


def _is_video_message(message):
    if message.video:
        return True
    if (
        message.document
        and (message.document.mime_type or "").startswith("video/")
    ):
        return True
    return False


def _format_media_label(messages):
    video_count = sum(1 for m in messages if _is_video_message(m))
    photo_count = len(messages) - video_count
    if video_count and not photo_count:
        return (
            f"🎬 {video_count} vidéo(s) prête(s)"
            if video_count > 1
            else "🎬 1 vidéo prête"
        )
    if photo_count and not video_count:
        return (
            f"📸 {photo_count} photo(s) prête(s)"
            if photo_count > 1
            else "📸 1 photo prête"
        )
    return (
        f"📸🎬 {len(messages)} média(s) prêt(s) "
        f"({photo_count} photo(s), {video_count} vidéo(s))"
    )


def _format_options_prompt(messages_or_count, options, caption=None):
    formats = []
    if options["feed"]:
        formats.append("Feed")
    if options["story"]:
        formats.append("Story")

    platforms = []
    if options["facebook"]:
        platforms.append("Facebook")
    if options["instagram"]:
        platforms.append("Instagram")
    if options.get("tiktok"):
        platforms.append("TikTok")

    if isinstance(messages_or_count, list):
        media_line = _format_media_label(messages_or_count)
    else:
        count = messages_or_count
        media_line = f"📸 {count} photo(s) prête(s)" if count > 1 else "📸 1 photo prête"

    if caption:
        preview = caption if len(caption) <= 300 else f"{caption[:300]}…"
        if options.get("story"):
            story_note = (
                " (affiché en haut de la Story)"
                if options.get("story_text", True)
                else " (Feed uniquement)"
            )
        else:
            story_note = ""
        caption_line = f"📝 Texte{story_note} : {preview}"
    else:
        caption_line = (
            "📝 Texte : Aucun (envoie un message texte pour en ajouter)"
        )

    return (
        f"{media_line} à publier.\n\n"
        f"Format : {', '.join(formats) if formats else 'Aucun'}\n"
        f"Réseaux : {', '.join(platforms) if platforms else 'Aucun'}\n"
        f"{caption_line}\n\n"
        "Coche tes choix puis appuie sur 🚀 Publier :"
    )


async def _download_and_prepare_item(
    message,
    context,
    need_feed,
    need_story,
    need_ig,
    story_text=None,
):
    """Download one Telegram photo/video/document and prepare selected formats."""
    is_video = _is_video_message(message)
    if message.photo:
        file_id = message.photo[-1].file_id
    elif message.video:
        file_id = message.video.file_id
    else:
        file_id = message.document.file_id

    telegram_file = await context.bot.get_file(file_id)

    if telegram_file.file_path.startswith("http"):
        telegram_media_url = telegram_file.file_path
    else:
        telegram_media_url = (
            f"https://api.telegram.org/file/"
            f"bot{TELEGRAM_TOKEN}/"
            f"{telegram_file.file_path.lstrip('/')}"
        )

    suffix = ".mp4" if is_video else ".jpg"
    with tempfile.NamedTemporaryFile(
        suffix=suffix,
        delete=False
    ) as temp_file:
        media_path = temp_file.name

    await telegram_file.download_to_drive(custom_path=media_path)

    if is_video:
        return {
            "is_video": True,
            "photo_path": media_path,
            "feed_path": media_path if need_feed else None,
            "story_path": media_path if need_story else None,
            "ig_feed_url": telegram_media_url if (need_feed and need_ig) else None,
            "ig_story_url": telegram_media_url if (need_story and need_ig) else None,
        }

    feed_path = None
    story_path = None
    ig_feed_url = None
    ig_story_url = None

    if need_feed:
        feed_path, feed_modified = await asyncio.to_thread(
            prepare_feed_image,
            media_path
        )
        if need_ig:
            if feed_modified:
                ig_feed_url = await asyncio.to_thread(
                    get_public_url_for_local_image,
                    feed_path
                )
            else:
                ig_feed_url = telegram_media_url

    if need_story:
        story_path, story_modified = await asyncio.to_thread(
            prepare_story_image,
            media_path,
            story_text,
        )
        if need_ig:
            if story_modified:
                ig_story_url = await asyncio.to_thread(
                    get_public_url_for_local_image,
                    story_path
                )
            else:
                ig_story_url = telegram_media_url

    return {
        "is_video": False,
        "photo_path": media_path,
        "feed_path": feed_path,
        "story_path": story_path,
        "ig_feed_url": ig_feed_url,
        "ig_story_url": ig_story_url,
    }


def _publish_fb_album_from_paths(feed_paths, caption=None):
    """Upload all Feed images unpublished and publish them in 1 FB post."""
    photo_ids = [upload_story_photo(p) for p in feed_paths]
    return publish_feed_album(photo_ids, caption=caption)


async def _schedule_quota_retry(
    messages,
    context,
    status,
    options,
    pending_labels,
    retry_attempt,
    caption=None,
):
    """Wait progressively and retry remaining targets once Meta quota recovers."""
    retry_id = uuid.uuid4().hex[:10]
    delay_s = RETRY_DELAYS_SECONDS[
        min(retry_attempt, len(RETRY_DELAYS_SECONDS) - 1)
    ]
    delay_min = delay_s // 60

    cancel_markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "❌ Annuler la relance",
                callback_data=f"pub:{retry_id}:cancel_retry",
            )
        ]
    ])

    await status.edit_text(
        f"{status.text}\n\n"
        f"⏳ Limite Meta atteinte. Relance auto de {len(pending_labels)} "
        f"publication(s) dans {delay_min} min (tentative {retry_attempt + 1}/"
        f"{len(RETRY_DELAYS_SECONDS)}).",
        reply_markup=cancel_markup,
    )

    async def _runner():
        try:
            await asyncio.sleep(delay_s)

            usage_pct = await asyncio.to_thread(get_app_usage_max_pct)
            if usage_pct >= 85 and retry_attempt + 1 < len(RETRY_DELAYS_SECONDS):
                logger.info(
                    "App usage still high (%s%%); deferring retry %s",
                    usage_pct,
                    retry_id,
                )
                await _schedule_quota_retry(
                    messages,
                    context,
                    status,
                    options,
                    pending_labels,
                    retry_attempt + 1,
                    caption=caption,
                )
                return

            retry_msg = await messages[0].reply_text(
                f"🔄 Reprise automatique ({len(pending_labels)} publication(s))..."
            )
            await _process_photo_batch(
                messages,
                context,
                retry_msg,
                options,
                only_labels=set(pending_labels),
                retry_attempt=retry_attempt + 1,
                caption=caption,
            )
        except asyncio.CancelledError:
            logger.info("Scheduled retry %s cancelled", retry_id)
        finally:
            _retry_tasks.pop(retry_id, None)

    _retry_tasks[retry_id] = asyncio.create_task(_runner())


async def _process_photo_batch(
    messages,
    context,
    status,
    options,
    only_labels=None,
    retry_attempt=0,
    caption=None,
):
    """Publish 1 photo or an album sequentially with pacing and quota recovery."""
    items = []

    try:
        async with _get_publish_lock():
            count = len(messages)
            need_feed = options["feed"]
            need_story = options["story"]
            need_fb = options["facebook"]
            need_ig = options["instagram"]
            need_tt = options.get("tiktok", False)

            await status.edit_text(
                f"📥 Préparation de {count} média(s)..."
            )

            if caption is None:
                caption = next(
                    (m.caption for m in messages if m.caption),
                    None
                )

            story_text = (
                caption
                if (caption and options.get("story_text", True))
                else None
            )

            items = []
            for m in messages:
                items.append(
                    await _download_and_prepare_item(
                        m,
                        context,
                        need_feed,
                        need_story,
                        need_ig or need_tt,
                        story_text=story_text,
                    )
                )

            targets = []
            photo_items = [it for it in items if not it["is_video"]]
            video_items = [it for it in items if it["is_video"]]

            if need_fb and need_feed:
                if count == 1:
                    if items[0]["is_video"]:
                        targets.append((
                            "📘 FB Feed (Vidéo)",
                            publish_feed_video,
                            (items[0]["feed_path"], caption),
                        ))
                    else:
                        targets.append((
                            "📘 FB Feed",
                            publish_feed,
                            (items[0]["feed_path"], caption),
                        ))
                elif not video_items:
                    feed_paths = [it["feed_path"] for it in photo_items]
                    targets.append((
                        "📘 FB Feed (Album)",
                        _publish_fb_album_from_paths,
                        (feed_paths, caption),
                    ))
                else:
                    if len(photo_items) == 1:
                        targets.append((
                            "📘 FB Feed (Photo)",
                            publish_feed,
                            (photo_items[0]["feed_path"], caption),
                        ))
                    elif len(photo_items) > 1:
                        feed_paths = [it["feed_path"] for it in photo_items]
                        targets.append((
                            "📘 FB Feed (Album)",
                            _publish_fb_album_from_paths,
                            (feed_paths, caption),
                        ))
                    for v_idx, v_it in enumerate(video_items, start=1):
                        v_suffix = f" {v_idx}/{len(video_items)}" if len(video_items) > 1 else ""
                        targets.append((
                            f"📘 FB Feed (Vidéo{v_suffix})",
                            publish_feed_video,
                            (v_it["feed_path"], caption),
                        ))

            if need_ig and need_feed:
                if count == 1:
                    if items[0]["is_video"]:
                        targets.append((
                            "📸 IG Feed (Reel)",
                            publish_instagram_video_feed,
                            (items[0]["ig_feed_url"], caption),
                        ))
                    else:
                        targets.append((
                            "📸 IG Feed",
                            publish_instagram_feed,
                            (items[0]["ig_feed_url"], caption),
                        ))
                else:
                    ig_feed_items = [
                        (it["ig_feed_url"], it["is_video"])
                        for it in items
                    ]
                    targets.append((
                        "📸 IG Feed (Carrousel)",
                        publish_instagram_carousel,
                        (ig_feed_items, caption),
                    ))

            if need_tt and need_feed:
                if photo_items:
                    tt_photo_paths = [it["feed_path"] for it in photo_items]
                    tt_fallback_urls = [it["ig_feed_url"] for it in photo_items]
                    tt_label = (
                        "🎵 TikTok (Photos)"
                        if len(tt_photo_paths) > 1
                        else "🎵 TikTok (Photo)"
                    )
                    targets.append((
                        tt_label,
                        publish_tiktok_photos_from_paths,
                        (tt_photo_paths, tt_fallback_urls, caption),
                    ))
                for v_idx, v_it in enumerate(video_items, start=1):
                    v_suffix = (
                        f" {v_idx}/{len(video_items)}"
                        if len(video_items) > 1
                        else ""
                    )
                    targets.append((
                        f"🎵 TikTok (Vidéo{v_suffix})",
                        publish_tiktok_video,
                        (v_it["feed_path"], caption),
                    ))

            if need_story:
                for idx, it in enumerate(items, start=1):
                    suffix = f" {idx}/{count}" if count > 1 else ""
                    if need_fb:
                        if it["is_video"]:
                            targets.append((
                                f"📱 FB Story (Vidéo){suffix}",
                                publish_facebook_video_story,
                                (it["story_path"],),
                            ))
                        else:
                            targets.append((
                                f"📱 FB Story{suffix}",
                                publish_facebook_story,
                                (it["story_path"],),
                            ))
                    if need_ig:
                        if it["is_video"]:
                            targets.append((
                                f"📲 IG Story (Vidéo){suffix}",
                                publish_instagram_video_story,
                                (it["ig_story_url"],),
                            ))
                        else:
                            targets.append((
                                f"📲 IG Story{suffix}",
                                publish_instagram_story,
                                (it["ig_story_url"],),
                            ))

            if only_labels is not None:
                targets = [t for t in targets if t[0] in only_labels]

            await status.edit_text(
                f"🚀 Publication séquentielle de {len(targets)} élément(s)..."
            )

            lines = []
            errors = []
            rate_limited_remaining = []

            for idx, (label, fn, args) in enumerate(targets):
                if idx > 0:
                    await asyncio.sleep(PUBLISH_STEP_DELAY)

                try:
                    res = await asyncio.to_thread(fn, *args)
                    lines.append(f"{label} : ✅ {res}")
                except MetaAPIError as exc:
                    logger.error(
                        "%s failed (code=%s, fbtrace_id=%s): %s",
                        label,
                        exc.code,
                        exc.fbtrace_id,
                        exc,
                    )
                    lines.append(f"{label} : ❌")
                    errors.append(f"{label} -> {exc}")

                    if exc.is_rate_limit:
                        rate_limited_remaining = [
                            t[0] for t in targets[idx:]
                        ]
                        for skipped_label in targets[idx + 1:]:
                            lines.append(f"{skipped_label[0]} : ⏸️ en attente")
                        break
                except Exception as exc:
                    logger.exception("%s failed", label)
                    lines.append(f"{label} : ❌")
                    errors.append(f"{label} -> {exc}")

            if not errors:
                header = "🎉 PUBLICATION TERMINÉE !\n\n"
            elif len(errors) < len(targets) and not rate_limited_remaining:
                header = "⚠️ PUBLICATION PARTIELLE\n\n"
            elif rate_limited_remaining and any("✅" in ln for ln in lines):
                header = "⚠️ PUBLICATION EN PAUSE (QUOTA)\n\n"
            else:
                header = "❌ ERREUR DE PUBLICATION\n\n"

            summary = header + "\n".join(lines)

            if errors:
                detail_text = "\n".join(errors)[:2000]
                summary += f"\n\nDétail :\n{detail_text}"

            await status.edit_text(summary)

            if (
                rate_limited_remaining
                and retry_attempt < len(RETRY_DELAYS_SECONDS)
            ):
                await _schedule_quota_retry(
                    messages,
                    context,
                    status,
                    options,
                    rate_limited_remaining,
                    retry_attempt,
                    caption=caption,
                )

    except Exception as exc:

        logger.exception("Publication process failed")

        await status.edit_text(
            f"❌ ERREUR DE PUBLICATION\n\nDétail :\n{str(exc)[:2500]}"
        )

    finally:

        temp_paths = set()
        for it in items:
            temp_paths.update(
                p for p in (it["photo_path"], it["feed_path"], it["story_path"]) if p
            )
        for path in temp_paths:
            if os.path.exists(path):
                os.remove(path)


def _clear_active_caption_batch(chat_id, batch_id):
    if _active_caption_batch.get(chat_id) == batch_id:
        _active_caption_batch.pop(chat_id, None)


async def _prompt_publish_options(messages):
    """Send checkbox keyboard to let user choose Feed/Story, FB/IG, and caption."""
    batch_id = uuid.uuid4().hex[:10]
    chat_id = str(messages[0].chat_id)
    initial_caption = next(
        (m.caption for m in messages if m.caption),
        None
    )
    options = {
        "feed": True,
        "story": True,
        "facebook": True,
        "instagram": True,
        "tiktok": is_tiktok_configured(),
        "story_text": True,
    }
    prompt_msg = await messages[0].reply_text(
        _format_options_prompt(messages, options, initial_caption),
        reply_markup=_build_options_keyboard(
            batch_id, options, has_caption=bool(initial_caption)
        ),
    )

    _pending_batches[batch_id] = {
        "messages": messages,
        "options": options,
        "caption": initial_caption,
        "prompt_message": prompt_msg,
        "chat_id": chat_id,
    }
    _active_caption_batch[chat_id] = batch_id


async def _flush_media_group(group_id):
    """Wait briefly for all album messages to arrive, then prompt options."""
    await asyncio.sleep(MEDIA_GROUP_WAIT_SECONDS)
    messages = _media_groups.pop(group_id, [])
    _media_group_tasks.pop(group_id, None)

    if not messages:
        return

    messages.sort(key=lambda m: m.message_id)
    await _prompt_publish_options(messages)


async def handle_photo(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_authorized(update):
        logger.warning("Unauthorized Telegram request")
        return

    message = update.message

    if not message or (
        not message.photo
        and not message.video
        and not message.document
    ):
        return

    group_id = message.media_group_id

    if group_id:
        _media_groups.setdefault(group_id, []).append(message)

        existing_task = _media_group_tasks.get(group_id)
        if existing_task:
            existing_task.cancel()

        _media_group_tasks[group_id] = asyncio.create_task(
            _flush_media_group(group_id)
        )
        return

    await _prompt_publish_options([message])


async def handle_publish_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    if not query:
        return

    if not is_authorized(update):
        await query.answer("Non autorisé.", show_alert=True)
        return

    parts = (query.data or "").split(":")
    if len(parts) < 3 or parts[0] != "pub":
        await query.answer()
        return

    batch_id = parts[1]
    action = parts[2]

    if action == "cancel_retry":
        task = _retry_tasks.pop(batch_id, None)
        if task:
            task.cancel()
            await query.answer("Relance annulée")
            await query.edit_message_text(
                f"{query.message.text}\n\n🛑 Relance automatique annulée."
            )
        else:
            await query.answer("Aucune relance en cours.", show_alert=True)
        return

    batch = _pending_batches.get(batch_id)

    if not batch:
        await query.answer("Cette demande a expiré.", show_alert=True)
        await query.edit_message_text("⌛ Demande expirée. Renvoie la photo.")
        return

    options = batch["options"]
    messages = batch["messages"]
    caption = batch.get("caption")
    chat_id = batch.get("chat_id")

    if action == "toggle" and len(parts) == 4:
        key = parts[3]
        if key == "tiktok" and not options.get("tiktok") and not is_tiktok_configured():
            await query.answer(
                "Configure TIKTOK_CLIENT_KEY, TIKTOK_CLIENT_SECRET et "
                "TIKTOK_REFRESH_TOKEN dans .env / Render.",
                show_alert=True,
            )
            return
        if key in options:
            options[key] = not options[key]
        await query.answer()
        await query.edit_message_text(
            _format_options_prompt(messages, options, caption),
            reply_markup=_build_options_keyboard(
                batch_id, options, has_caption=bool(caption)
            ),
        )
        return

    if action == "caption":
        if chat_id:
            _active_caption_batch[chat_id] = batch_id
        await query.answer("Envoie maintenant ton texte dans le chat.")
        await query.message.reply_text(
            "✏️ Envoie maintenant le texte (légende) pour Facebook et Instagram :"
        )
        return

    if action == "clear_caption":
        batch["caption"] = None
        await query.answer("Texte effacé")
        await query.edit_message_text(
            _format_options_prompt(messages, options, None),
            reply_markup=_build_options_keyboard(
                batch_id, options, has_caption=False
            ),
        )
        return

    if action == "cancel":
        _pending_batches.pop(batch_id, None)
        if chat_id:
            _clear_active_caption_batch(chat_id, batch_id)
        await query.answer("Annulé")
        await query.edit_message_text("❌ Publication annulée.")
        return

    if action == "go":
        if not (options["feed"] or options["story"]):
            await query.answer(
                "Sélectionne au moins Feed ou Story !",
                show_alert=True,
            )
            return
        if not (
            options["facebook"]
            or options["instagram"]
            or options.get("tiktok")
        ):
            await query.answer(
                "Sélectionne au moins Facebook, Instagram ou TikTok !",
                show_alert=True,
            )
            return

        _pending_batches.pop(batch_id, None)
        if chat_id:
            _clear_active_caption_batch(chat_id, batch_id)
        await query.answer("Publication lancée !")
        await _process_photo_batch(
            messages,
            context,
            query.message,
            options,
            caption=caption,
        )


# ==================================================
# TEXT CAPTION HANDLER
# ==================================================

async def handle_text(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    if not is_authorized(update):
        return

    message = update.message
    if not message or not message.text:
        return

    chat_id = str(update.effective_chat.id)
    batch_id = _active_caption_batch.get(chat_id)
    batch = _pending_batches.get(batch_id) if batch_id else None

    if not batch:
        await message.reply_text(
            "📷 Envoie d'abord une photo ou une vidéo (avec ou sans texte) "
            "pour publier sur Facebook et Instagram."
        )
        return

    new_caption = message.text.strip()
    if not new_caption:
        await message.reply_text("✏️ Envoie un texte non vide.")
        return

    batch["caption"] = new_caption
    options = batch["options"]
    messages = batch["messages"]
    prompt_msg = batch.get("prompt_message")

    try:
        if prompt_msg:
            await prompt_msg.edit_text(
                _format_options_prompt(messages, options, new_caption),
                reply_markup=_build_options_keyboard(
                    batch_id, options, has_caption=True
                ),
            )
        await message.reply_text(
            "✅ Texte enregistré pour Facebook et Instagram !\n"
            "Appuie sur 🚀 Publier quand tu es prêt."
        )
    except Exception as exc:
        logger.warning("Failed to update prompt with caption: %s", exc)
        await message.reply_text(
            _format_options_prompt(messages, options, new_caption),
            reply_markup=_build_options_keyboard(
                batch_id, options, has_caption=True
            ),
        )


# ==================================================
# OTHER MESSAGES
# ==================================================

async def handle_unsupported(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not is_authorized(update):
        return

    await update.message.reply_text(
        "📷 Envoie une photo ou une vidéo pour publier sur Facebook et Instagram."
    )


# ==================================================
# HEALTH CHECK SERVER (RENDER / CLOUD HOSTING)
# ==================================================

class _HealthHandler(BaseHTTPRequestHandler):
    def _send_html(self, status_code, body_html):
        data = body_html.encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _redirect_uri(self):
        explicit = os.getenv("TIKTOK_REDIRECT_URI")
        if explicit:
            return explicit
        host = self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "127.0.0.1"
        proto = self.headers.get("X-Forwarded-Proto") or ("http" if "127.0.0.1" in host or "localhost" in host else "https")
        return f"{proto}://{host}/tiktok/callback"

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path in ("/", "/health", "/healthz"):
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"ok")
            return

        if path == "/terms":
            self._send_html(
                200,
                "<!DOCTYPE html><html><head><meta charset='utf-8'>"
                "<title>Terms of Service - Social Publisher iWeb</title></head>"
                "<body style='font-family:sans-serif;max-width:760px;margin:40px auto;line-height:1.6'>"
                "<h1>Terms of Service — Social Publisher iWeb</h1>"
                "<p>Last updated: December 2026</p>"
                "<p>Social Publisher iWeb is an internal social media management tool used by authorized "
                "store administrators to publish product photos and videos to their connected Facebook, "
                "Instagram, and TikTok accounts via a private Telegram bot.</p>"
                "<h2>1. Authorized Use</h2>"
                "<p>Only authorized account owners may connect their social media accounts via OAuth 2.0 "
                "and publish content through the service. Users are solely responsible for ensuring that "
                "uploaded media complies with TikTok, Meta, and applicable copyright laws.</p>"
                "<h2>2. Third-Party Services</h2>"
                "<p>This application integrates with TikTok APIs, Meta Graph API, and Telegram Bot API. "
                "Use of those platforms remains subject to their respective terms of service.</p>"
                "<h2>3. Availability</h2>"
                "<p>The service is provided as-is without warranty of uninterrupted availability.</p>"
                "</body></html>"
            )
            return

        if path == "/privacy":
            self._send_html(
                200,
                "<!DOCTYPE html><html><head><meta charset='utf-8'>"
                "<title>Privacy Policy - Social Publisher iWeb</title></head>"
                "<body style='font-family:sans-serif;max-width:760px;margin:40px auto;line-height:1.6'>"
                "<h1>Privacy Policy — Social Publisher iWeb</h1>"
                "<p>Last updated: December 2026</p>"
                "<p>Social Publisher iWeb respects your privacy and handles account credentials strictly "
                "to publish content requested by the authorized user.</p>"
                "<h2>1. Data Collected</h2>"
                "<p>When you authorize your TikTok account via Login Kit, we receive OAuth access and "
                "refresh tokens scoped to <code>user.info.basic</code>, <code>video.publish</code>, and "
                "<code>video.upload</code>. Media files sent via Telegram are processed temporarily in "
                "memory/temporary storage and deleted immediately after publishing.</p>"
                "<h2>2. How We Use Data</h2>"
                "<p>Tokens and media are used exclusively to publish posts requested by the account owner. "
                "We do not sell, rent, or share user data with third parties.</p>"
                "<h2>3. Revoking Access</h2>"
                "<p>You can revoke access at any time from your TikTok account security settings.</p>"
                "</body></html>"
            )
            return

        if path.startswith("/media/") and path.endswith(".jpg"):
            token = path[len("/media/"):]
            with _tiktok_lock:
                img_bytes = _tiktok_hosted_photos.get(token)
            if not img_bytes:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(img_bytes)))
            self.end_headers()
            self.wfile.write(img_bytes)
            return

        if (
            TIKTOK_SITE_VERIFICATION
            and path.endswith(".txt")
            and "tiktok" in path.lower()
        ):
            data = TIKTOK_SITE_VERIFICATION.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        if path == "/tiktok/login":
            if not TIKTOK_CLIENT_KEY:
                self._send_html(500, "<h3>TIKTOK_CLIENT_KEY manquant dans Render/Environment.</h3>")
                return
            query = urlencode({
                "client_key": TIKTOK_CLIENT_KEY,
                "scope": "user.info.basic,video.publish,video.upload",
                "response_type": "code",
                "redirect_uri": self._redirect_uri(),
                "state": uuid.uuid4().hex[:12],
            })
            self.send_response(302)
            self.send_header("Location", f"https://www.tiktok.com/v2/auth/authorize/?{query}")
            self.end_headers()
            return

        if path == "/tiktok/callback":
            params = parse_qs(parsed.query)
            if "error" in params:
                err = html.escape(params.get("error_description", params["error"])[0])
                self._send_html(400, f"<h3>Erreur TikTok :</h3><pre>{err}</pre>")
                return
            code = (params.get("code") or [None])[0]
            if not code:
                self._send_html(400, "<h3>Paramètre code manquant.</h3>")
                return
            if not (TIKTOK_CLIENT_KEY and TIKTOK_CLIENT_SECRET):
                self._send_html(500, "<h3>TIKTOK_CLIENT_KEY ou TIKTOK_CLIENT_SECRET manquant.</h3>")
                return

            resp = requests.post(
                f"{TIKTOK_API_URL}/oauth/token/",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                data={
                    "client_key": TIKTOK_CLIENT_KEY,
                    "client_secret": TIKTOK_CLIENT_SECRET,
                    "code": code,
                    "grant_type": "authorization_code",
                    "redirect_uri": self._redirect_uri(),
                },
                timeout=TIMEOUT,
            )
            try:
                payload = resp.json()
            except ValueError:
                self._send_html(500, f"<pre>Réponse invalide : {html.escape(resp.text[:500])}</pre>")
                return

            if not resp.ok or "access_token" not in payload:
                self._send_html(400, f"<h3>Échec OAuth TikTok :</h3><pre>{html.escape(json.dumps(payload, indent=2, ensure_ascii=False))}</pre>")
                return

            with _tiktok_lock:
                _tiktok_token_state["access_token"] = payload["access_token"]
                _tiktok_token_state["expires_at"] = time.monotonic() + max(60, int(payload.get("expires_in", 86400)) - 120)
                if payload.get("refresh_token"):
                    _tiktok_token_state["refresh_token"] = payload["refresh_token"]

            rt = html.escape(payload.get("refresh_token", ""))
            at = html.escape(payload.get("access_token", ""))
            self._send_html(
                200,
                "<h2>✅ Compte TikTok connecté !</h2>"
                "<p>Copie cette variable dans <b>Render → Environment</b> pour qu'elle reste active après redémarrage :</p>"
                f"<pre>TIKTOK_REFRESH_TOKEN={rt}</pre>"
                "<p>Token temporaire (24h, déjà actif en mémoire maintenant) :</p>"
                f"<pre>TIKTOK_ACCESS_TOKEN={at}</pre>"
            )
            return

        self.send_response(404)
        self.end_headers()

    def log_message(self, format, *args):
        return


def _start_health_server():
    """Start minimal HTTP server when PORT is set (required on Render free tier)."""
    port_raw = os.getenv("PORT")
    if not port_raw:
        return None
    try:
        port = int(port_raw)
    except ValueError:
        logger.warning("Invalid PORT value: %s", port_raw)
        return None

    server = ThreadingHTTPServer(("0.0.0.0", port), _HealthHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    logger.info("Health check server listening on 0.0.0.0:%s", port)
    return server


# ==================================================
# MAIN
# ==================================================

def main():

    validate_config()
    _start_health_server()

    application = (
        Application.builder()
        .token(TELEGRAM_TOKEN)
        .connect_timeout(30)
        .read_timeout(60)
        .write_timeout(60)
        .pool_timeout(30)
        .concurrent_updates(True)
        .build()
    )

    application.add_handler(
        CommandHandler("start", start)
    )

    application.add_handler(
        CallbackQueryHandler(
            handle_publish_callback,
            pattern=r"^pub:",
        )
    )

    application.add_handler(
        MessageHandler(
            filters.PHOTO
            | filters.Document.IMAGE
            | filters.VIDEO
            | filters.Document.VIDEO,
            handle_photo
        )
    )

    application.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            handle_text
        )
    )

    application.add_handler(
        MessageHandler(
            filters.ALL & ~filters.COMMAND,
            handle_unsupported
        )
    )

    logger.info("Social Publisher V1 started")

    application.run_polling(
        allowed_updates=Update.ALL_TYPES
    )


if __name__ == "__main__":
    main()
