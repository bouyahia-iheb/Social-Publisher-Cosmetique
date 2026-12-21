# Social Publisher — Bot Telegram vers Facebook & Instagram

Bot Python (`python-telegram-bot`) permettant d’envoyer une photo ou un album depuis Telegram et de publier automatiquement sur **Facebook (Feed & Story)** et **Instagram (Feed & Story)** via l’API Meta Graph (`v27.0`).

---

## 1. Structure du projet

- `main.py` : code principal du bot Telegram, traitement d’images (`Pillow`), appels Meta Graph API, file séquentielle et reprise après quota.
- `requirements.txt` : dépendances Python (`python-telegram-bot==20.8`, `requests==2.32.3`, `python-dotenv==1.0.1`, `Pillow>=10.0.0`).
- `.env` : variables sensibles et identifiants (ignoré par Git).
- `.gitignore` : exclut `.env`, `venv/`, `__pycache__/`, `*.pyc`, `.DS_Store`, `meta_errors.jsonl`.
- `meta_errors.jsonl` : journal généré automatiquement à chaque erreur Meta API (horodatage, `endpoint`, `code`, `subcode`, `message`, `fbtrace_id`).

---

## 2. Configuration (`.env`)

Variables attendues dans `.env` (sans jamais les commiter) :

```env
TELEGRAM_TOKEN=...
TELEGRAM_CHAT_ID=...
FACEBOOK_PAGE_ID=...
FACEBOOK_PAGE_ACCESS_TOKEN=...
INSTAGRAM_ACCOUNT_ID=...
GRAPH_API_VERSION=v27.0
```

### Important sur `FACEBOOK_PAGE_ACCESS_TOKEN`

- Doit être un **Page Access Token** (`Type: Page` dans l’Access Token Debugger), **jamais** un `User Token` (sinon Meta renvoie `(#200) publish_actions`).
- Pour qu’il n’expire pas (`Expiration: Jamais`) :
  1. Générer un User Token avec les permissions `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`, `instagram_basic`, `instagram_content_publish`.
  2. L’étendre en User Token longue durée (60 jours) via `oauth/access_token` (`grant_type=fb_exchange_token`) ou le bouton **Étendre le token d’accès** du Débogueur.
  3. Appeler `GET /me/accounts?fields=id,name,access_token` et copier l’`access_token` de la Page cible (ou utiliser un **System User** dans Meta Business Suite avec expiration **Jamais**).

---

## 3. Ce qui a été implémenté et comment ça fonctionne

### A. Réception Telegram & Albums (`media_group_id`)

- Accepte les **photos** (`filters.PHOTO`) et les **images envoyées en Fichier/Document** sans compression (`filters.Document.IMAGE`).
- Regroupe automatiquement les photos d’un même album Telegram (`media_group_id`) pendant `MEDIA_GROUP_WAIT_SECONDS = 1.8` s dans `_flush_media_group()`.
- Timeouts HTTP Telegram augmentés dans `main()` (`connect_timeout=30`, `read_timeout=60`, `write_timeout=60`, `pool_timeout=30`) pour éviter les `Timed out` sur les gros fichiers.

### B. Menu interactif à cases à cocher

- À la réception d’1 photo ou d’un album, `_prompt_publish_options()` envoie un clavier inline (`InlineKeyboardMarkup`) avec 2 lignes de cases à cocher (`✅` / `⬜️`) :
  - **Format** : `Feed` | `Story`
  - **Réseaux** : `Facebook` | `Instagram`
  - **Actions** : `🚀 Publier` | `❌ Annuler`
- `handle_publish_callback()` gère les clics (`pub:<batch_id>:toggle:<key>`, `go`, `cancel`, `cancel_retry`).
- Seules les cibles cochées sont préparées, uploadées et publiées.

### C. Adaptation automatique des tailles d’images (`Pillow`)

- **Feed** (`prepare_feed_image`) :
  - Conserve le ratio d’origine s’il est déjà accepté par Instagram (`0.8 <= largeur/hauteur <= 1.91`).
  - Sinon, centre l’image entière sur un fond flouté/assombri (`_render_padded_canvas`) en `1080×1350` (`4:5`) si trop haute, ou `1080×566` (`1.91:1`) si trop large.
- **Story** (`prepare_story_image`) :
  - Conserve l’image si elle est déjà proche de `9:16` (`±0.03`).
  - Sinon, la centre entière sur un fond flouté/assombri en `1080×1920`.
- **URL publique pour Instagram** :
  - Si l’image n’a pas été modifiée, le bot utilise l’URL HTTPS Telegram (`telegram_file.file_path`).
  - Si l’image a été adaptée localement, `get_public_url_for_local_image()` l’uploade en photo non publiée sur Facebook et récupère son URL CDN Meta (`fields=images`).
- **Aucun stockage local persistant** : tous les fichiers temporaires (`photo_path`, `feed_path`, `story_path`) sont supprimés dans le bloc `finally` après chaque publication.

### D. Publication Album / Carrousel & Stories

- **1 photo** :
  - FB Feed : `POST /{page_id}/photos` (`published=true`)
  - FB Story : `upload_story_photo` (`published=false`) + `POST /{page_id}/photo_stories`
  - IG Feed : `POST /{ig_id}/media` + attente `status_code=FINISHED` (`_wait_for_ig_container`) + `POST /{ig_id}/media_publish`
  - IG Story : idem avec `media_type=STORIES`
- **Plusieurs photos (album)** :
  - FB Feed : **1 seul post album** via `publish_feed_album()` (`POST /{page_id}/feed` avec `attached_media[i]`).
  - IG Feed : **1 seul carrousel** (jusqu’à 10 photos) via `publish_instagram_carousel()` (`is_carousel_item=true`, puis `media_type=CAROUSEL`).
  - Stories : 1 Story par photo sur les réseaux cochés.

### E. Protection anti-rate-limit, logs et reprise après quota

- **Exécution strictement séquentielle** :
  - Verrou global `_get_publish_lock()` (`asyncio.Lock`) : un seul lot traité à la fois.
  - Les cibles d’un lot sont publiées l’une après l’autre (plus de rafales parallèles).
- **Espacement des appels API** :
  - `META_API_MIN_INTERVAL = 2.0` s entre deux requêtes Meta (`_wait_meta_pacing()` sous `_meta_lock`).
  - `PUBLISH_STEP_DELAY = 3.0` s entre chaque publication Feed/Story.
- **Pas de retry immédiat sur `code: 4`** :
  - `meta_get()` et `meta_post()` ne répètent jamais une requête échouée.
  - En cas d’erreur rate-limit (`code` dans `{4, 17, 32, 613}` ou HTTP `429`), `_process_photo_batch()` stoppe immédiatement les cibles restantes du lot pour ne pas saturer davantage l’API.
- **Journalisation des erreurs (`fbtrace_id`)** :
  - `_handle_meta_response()` enregistre chaque erreur dans `meta_errors.jsonl` (avec `timestamp`, `endpoint`, `http_status`, `code`, `subcode`, `message`, `fbtrace_id`).
- **Reprise progressive après récupération du quota** :
  - `_schedule_quota_retry()` planifie une relance automatique des seules cibles en attente selon les paliers `RETRY_DELAYS_SECONDS = (900, 1800, 3600)` (15 min → 30 min → 60 min).
  - Avant de relancer, `get_app_usage_max_pct()` vérifie l’en-tête `x-app-usage` (`< 85 %`).
  - Un bouton `❌ Annuler la relance` permet d’annuler la reprise depuis Telegram.

---

## 4. Lancement & Rappels utiles

```bash
# Démarrage standard
./venv/bin/python main.py

# Démarrage sur Mac sans mise en veille
caffeinate -i ./venv/bin/python main.py
```

- **Une seule instance** : ne jamais lancer deux fois `main.py` avec le même `TELEGRAM_TOKEN` (sinon erreur Telegram `Conflict`).
- **Quotas Meta à connaître** :
  - **Instagram API** : maximum `100` publications sur 24h glissantes (`GET /{ig_id}/content_publishing_limit?fields=config,quota_usage`).
  - **Facebook App** : limite horaire visible dans `x-app-usage` ou le Dashboard Meta (*Rate Limiting*).
