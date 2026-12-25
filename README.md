# Social Publisher — Bot Telegram vers Facebook & Instagram

Bot Python (`python-telegram-bot`) permettant d’envoyer une **photo, vidéo ou un album (photo/vidéo)** depuis Telegram — avec **texte / légende** — et de publier automatiquement sur **Facebook (Feed & Story)** et **Instagram (Feed / Reel & Story)** via l’API Meta Graph (`v27.0`).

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

- Accepte les **photos** (`filters.PHOTO`), les **images en Fichier/Document** sans compression (`filters.Document.IMAGE`), les **vidéos** (`filters.VIDEO`) et les **fichiers vidéo** (`filters.Document.VIDEO`).
- Regroupe automatiquement les photos/vidéos d’un même album Telegram (`media_group_id`) pendant `MEDIA_GROUP_WAIT_SECONDS = 1.8` s dans `_flush_media_group()`.
- Accepte les messages texte (`filters.TEXT & ~filters.COMMAND` via `handle_text()`) juste après un média pour définir ou modifier la légende avant de publier.
- Timeouts HTTP Telegram augmentés dans `main()` (`connect_timeout=30`, `read_timeout=60`, `write_timeout=60`, `pool_timeout=30`) pour éviter les `Timed out` sur les gros fichiers.
- **Limite Telegram Bot API** : le téléchargement automatique est limité à **20 Mo** par vidéo.

### B. Menu interactif & Texte / Légende

- À la réception d’1 média ou d’un album, `_prompt_publish_options()` envoie un clavier inline (`InlineKeyboardMarkup`) avec des cases à cocher (`✅` / `⬜️`) :
  - **Format** : `Feed` | `Story`
  - **Réseaux** : `Facebook` | `Instagram`
  - **Texte / Légende** : `✏️ Ajouter un texte` / `✏️ Modifier le texte` | `🗑 Effacer texte` (si un texte est présent)
  - **Option Story** (si `Story` est coché et qu’un texte est défini) : `✅ Afficher le texte sur la Story`
  - **Actions** : `🚀 Publier` | `❌ Annuler`
- Deux façons de fournir le texte :
  1. Directement en **légende** lors de l’envoi de la photo ou vidéo (ou de l’album).
  2. Par **message texte** envoyé juste après le média dans le chat.
- Le message d’options affiche un aperçu du texte (`📝 Texte : ...`, tronqué à 300 caractères à l’affichage ; le texte complet est publié et conservé en cas de relance automatique).
- `handle_publish_callback()` gère les clics (`pub:<batch_id>:toggle:<key>`, `caption`, `clear_caption`, `go`, `cancel`, `cancel_retry`).
- Seules les cibles cochées sont préparées, uploadées et publiées.

### C. Adaptation automatique des images & Texte sur Story (`Pillow`)

- **Feed** (`prepare_feed_image`) :
  - Conserve le ratio d’origine s’il est déjà accepté par Instagram (`0.8 <= largeur/hauteur <= 1.91`).
  - Sinon, centre l’image entière sur un fond flouté/assombri (`_render_padded_canvas`) en `1080×1350` (`4:5`) si trop haute, ou `1080×566` (`1.91:1`) si trop large.
  - L’image Feed reste **sans texte incrusté** (le texte est publié en légende native FB/IG).
- **Story** (`prepare_story_image`) :
  - Conserve l’image si elle est déjà proche de `9:16` (`±0.03`), sinon la centre sur un fond flouté/assombri en `1080×1920`.
  - Si un texte est fourni et que **`Afficher le texte sur la Story`** est activé, `_draw_story_text_overlay()` l’incruste dans un **bandeau blanc arrondi à écriture noire** placé dans la zone de sécurité en haut de la Story (non masqué par la barre IG/FB), avec retour à la ligne et taille de police dynamiques.
  - **Support des emojis couleur** : `_split_text_and_emojis()` et `_render_emoji_glyph()` rendent les emojis en couleur via `embedded_color=True` (`Apple Color Emoji.ttc` sur macOS, avec repli sur `NotoColorEmoji.ttf` / `seguiemj.ttf`), alignés avec le texte noir (sans carrés `□`).
  - *(Le texte incrusté s’applique aux **images** en Story ; les vidéos en Story sont publiées telles quelles.)*
- **URL publique pour Instagram** :
  - Si le média n’a pas été modifié localement, le bot utilise l’URL HTTPS Telegram (`telegram_file.file_path`).
  - Si l’image a été adaptée ou annotée localement (y compris une Story avec texte), `get_public_url_for_local_image()` l’uploade en photo non publiée sur Facebook et récupère son URL CDN Meta (`fields=images`).
- **Aucun stockage local persistant** : tous les fichiers temporaires (`photo_path`, `feed_path`, `story_path`) sont supprimés dans le bloc `finally` après chaque publication.

### D. Publication Photo, Vidéo, Album / Carrousel & Stories

- **1 photo** :
  - FB Feed : `POST /{page_id}/photos` (`published=true`, `caption`)
  - FB Story : `upload_story_photo` (`published=false`) + `POST /{page_id}/photo_stories`
  - IG Feed : `POST /{ig_id}/media` (`caption`) + attente `status_code=FINISHED` (`_wait_for_ig_container`) + `POST /{ig_id}/media_publish`
  - IG Story : idem avec `media_type=STORIES`
- **1 vidéo** :
  - FB Feed : `publish_feed_video()` → `POST /{page_id}/videos` (`description`)
  - FB Story : `publish_facebook_video_story()` → flux officiel en 3 phases (`upload_phase=start` → upload binaire vers `upload_url` → `upload_phase=finish` sur `/{page_id}/video_stories`)
  - IG Feed (Reel) : `publish_instagram_video_feed()` → `media_type=REELS`, `video_url`, `caption`, attente du traitement Meta (jusqu’à `36 × 5 s`) puis `media_publish`
  - IG Story : `publish_instagram_video_story()` → `media_type=STORIES`, `video_url`, attente puis `media_publish`
- **Plusieurs médias (album / carrousel)** :
  - FB Feed : **1 seul post album** pour les photos via `publish_feed_album()` (`POST /{page_id}/feed` avec `attached_media[i]`). Si le lot est mixte (photos + vidéos), les photos sont publiées en album/photo et chaque vidéo via `/videos`.
  - IG Feed : **1 seul carrousel** (jusqu’à 10 photos/vidéos) via `publish_instagram_carousel()` (`is_carousel_item=true`, puis `media_type=CAROUSEL`).
  - Stories : 1 Story par média (photo ou vidéo) sur les réseaux cochés.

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

- `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`, `TIKTOK_REFRESH_TOKEN` *(optionnel)* : identifiants TikTok Content Posting API v2.
- `TIKTOK_PRIVACY_LEVEL` : `SELF_ONLY` (par défaut pour une app non auditée / Sandbox) ou `PUBLIC_TO_EVERYONE` (une fois l’app validée par TikTok).
- `TIKTOK_POST_MODE` : `direct` (publication directe) ou `inbox` (envoi dans les brouillons TikTok).

---

## 5. Déploiement gratuit sur Render (Docker)

Le projet inclut un `Dockerfile` (avec `fonts-dejavu-core` et `fonts-noto-color-emoji` pour le rendu texte + emojis couleur sous Linux), un `.dockerignore`, un streaming vidéo économe en RAM et un serveur HTTP `/health` activé automatiquement lorsque la variable `PORT` est définie.

1. Pousser le dépôt sur GitHub (sans `.env`).
2. Sur **Render** : **New → Web Service** → sélectionner le dépôt → **Language : Docker** → plan **Free**.
3. Dans **Environment**, ajouter les variables de `.env` :
   - `TELEGRAM_TOKEN`
   - `TELEGRAM_CHAT_ID`
   - `FACEBOOK_PAGE_ID`
   - `FACEBOOK_PAGE_ACCESS_TOKEN`
   - `INSTAGRAM_ACCOUNT_ID`
   - `GRAPH_API_VERSION` (`v27.0`)
4. **Health Check Path** : `/health`.
5. Arrêter le bot local sur le Mac (pour éviter l’erreur Telegram `Conflict`).
6. *(Optionnel)* Configurer un ping externe gratuit (ex. UptimeRobot) vers `https://<ton-service>.onrender.com/health` toutes les **5 à 10 min** pour éviter la mise en veille après 15 min d’inactivité.
