
import os
import sys
import json
import time
import uuid
import asyncio
import logging
import tempfile
import threading
from datetime import datetime, timezone

import requests
from dotenv import load_dotenv
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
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


def _create_ig_carousel_item(image_url):
    container = meta_post(
        f"{INSTAGRAM_ACCOUNT_ID}/media",
        data={
            "image_url": image_url,
            "is_carousel_item": "true",
        }
    )
    creation_id = container.get("id")
    if not creation_id:
        raise RuntimeError(
            f"IG carousel item ID absent. Réponse : {container}"
        )
    _wait_for_ig_container(creation_id)
    return creation_id


def publish_instagram_carousel(image_urls, caption=None):
    """Publish up to 10 images as a single Instagram Carousel post."""
    child_ids = [
        _create_ig_carousel_item(url)
        for url in image_urls[:10]
    ]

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
        "Envoie une photo pour publier automatiquement :\n"
        "📘 Facebook Feed\n"
        "📱 Facebook Story\n"
        "📸 Instagram Feed\n"
        "📲 Instagram Story"
    )


# ==================================================
# TELEGRAM PHOTO HANDLER
# ==================================================

MEDIA_GROUP_WAIT_SECONDS = 1.8
_publish_lock = None
_media_groups = {}
_media_group_tasks = {}
_pending_batches = {}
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


def prepare_story_image(src_path):
    """Keep original if already ~9:16, else pad to 1080x1920."""
    with Image.open(src_path) as raw:
        img = ImageOps.exif_transpose(raw).convert("RGB")
        ratio = img.width / img.height

        if abs(ratio - (9 / 16)) <= 0.03:
            return src_path, False

        canvas = _render_padded_canvas(img, (1080, 1920))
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


def _build_options_keyboard(batch_id, options):
    def mark(key):
        return "✅" if options[key] else "⬜️"

    return InlineKeyboardMarkup([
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
        ],
        [
            InlineKeyboardButton(
                "🚀 Publier",
                callback_data=f"pub:{batch_id}:go",
            ),
            InlineKeyboardButton(
                "❌ Annuler",
                callback_data=f"pub:{batch_id}:cancel",
            ),
        ],
    ])


def _format_options_prompt(count, options):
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

    photo_label = f"{count} photo(s)" if count > 1 else "1 photo"
    return (
        f"📸 {photo_label} prête(s) à publier.\n\n"
        f"Format : {', '.join(formats) if formats else 'Aucun'}\n"
        f"Réseaux : {', '.join(platforms) if platforms else 'Aucun'}\n\n"
        "Coche tes choix puis appuie sur 🚀 Publier :"
    )


async def _download_and_prepare_item(message, context, need_feed, need_story, need_ig):
    """Download one Telegram photo/document and prepare selected formats."""
    file_id = (
        message.photo[-1].file_id
        if message.photo
        else message.document.file_id
    )

    telegram_file = await context.bot.get_file(file_id)

    if telegram_file.file_path.startswith("http"):
        telegram_image_url = telegram_file.file_path
    else:
        telegram_image_url = (
            f"https://api.telegram.org/file/"
            f"bot{TELEGRAM_TOKEN}/"
            f"{telegram_file.file_path.lstrip('/')}"
        )

    with tempfile.NamedTemporaryFile(
        suffix=".jpg",
        delete=False
    ) as temp_file:
        photo_path = temp_file.name

    await telegram_file.download_to_drive(custom_path=photo_path)

    feed_path = None
    story_path = None
    ig_feed_url = None
    ig_story_url = None

    if need_feed:
        feed_path, feed_modified = await asyncio.to_thread(
            prepare_feed_image,
            photo_path
        )
        if need_ig:
            if feed_modified:
                ig_feed_url = await asyncio.to_thread(
                    get_public_url_for_local_image,
                    feed_path
                )
            else:
                ig_feed_url = telegram_image_url

    if need_story:
        story_path, story_modified = await asyncio.to_thread(
            prepare_story_image,
            photo_path
        )
        if need_ig:
            if story_modified:
                ig_story_url = await asyncio.to_thread(
                    get_public_url_for_local_image,
                    story_path
                )
            else:
                ig_story_url = telegram_image_url

    return {
        "photo_path": photo_path,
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

            await status.edit_text(
                f"📥 Préparation de {count} photo(s)..."
            )

            items = []
            for m in messages:
                items.append(
                    await _download_and_prepare_item(
                        m, context, need_feed, need_story, need_ig
                    )
                )

            caption = next(
                (m.caption for m in messages if m.caption),
                None
            )

            targets = []

            if need_fb and need_feed:
                if count == 1:
                    targets.append((
                        "📘 FB Feed",
                        publish_feed,
                        (items[0]["feed_path"], caption),
                    ))
                else:
                    feed_paths = [it["feed_path"] for it in items]
                    targets.append((
                        "📘 FB Feed (Album)",
                        _publish_fb_album_from_paths,
                        (feed_paths, caption),
                    ))

            if need_ig and need_feed:
                if count == 1:
                    targets.append((
                        "📸 IG Feed",
                        publish_instagram_feed,
                        (items[0]["ig_feed_url"], caption),
                    ))
                else:
                    ig_feed_urls = [it["ig_feed_url"] for it in items]
                    targets.append((
                        "📸 IG Feed (Carrousel)",
                        publish_instagram_carousel,
                        (ig_feed_urls, caption),
                    ))

            if need_story:
                for idx, it in enumerate(items, start=1):
                    suffix = f" {idx}/{count}" if count > 1 else ""
                    if need_fb:
                        targets.append((
                            f"📱 FB Story{suffix}",
                            publish_facebook_story,
                            (it["story_path"],),
                        ))
                    if need_ig:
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


async def _prompt_publish_options(messages):
    """Send checkbox keyboard to let user choose Feed/Story and FB/IG."""
    batch_id = uuid.uuid4().hex[:10]
    options = {
        "feed": True,
        "story": True,
        "facebook": True,
        "instagram": True,
    }
    _pending_batches[batch_id] = {
        "messages": messages,
        "options": options,
    }

    await messages[0].reply_text(
        _format_options_prompt(len(messages), options),
        reply_markup=_build_options_keyboard(batch_id, options),
    )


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

    if not message or (not message.photo and not message.document):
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

    if action == "toggle" and len(parts) == 4:
        key = parts[3]
        if key in options:
            options[key] = not options[key]
        await query.answer()
        await query.edit_message_text(
            _format_options_prompt(len(messages), options),
            reply_markup=_build_options_keyboard(batch_id, options),
        )
        return

    if action == "cancel":
        _pending_batches.pop(batch_id, None)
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
        if not (options["facebook"] or options["instagram"]):
            await query.answer(
                "Sélectionne au moins Facebook ou Instagram !",
                show_alert=True,
            )
            return

        _pending_batches.pop(batch_id, None)
        await query.answer("Publication lancée !")
        await _process_photo_batch(messages, context, query.message, options)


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
        "📷 Envoie une photo pour publier sur Facebook."
    )


# ==================================================
# MAIN
# ==================================================

def main():

    validate_config()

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
            filters.PHOTO | filters.Document.IMAGE,
            handle_photo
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
