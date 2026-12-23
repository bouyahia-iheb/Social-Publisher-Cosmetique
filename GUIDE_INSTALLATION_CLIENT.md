# Guide d’installation complet chez le client (Pas à pas détaillé)

Ce guide explique **clic par clic** comment configurer un nouveau magasin client, récupérer ses 6 variables `.env` et installer `SocialPublisher` sur son PC.

---

## Étape 1 — Créer le Bot Telegram du client (`TELEGRAM_TOKEN`)

1. Ouvrez **Telegram** (sur votre téléphone ou celui du client).
2. Dans la barre de recherche en haut, tapez **`@BotFather`** et ouvrez le bot officiel (avec le badge bleu vérifié).
3. Cliquez sur **Démarrer** (ou envoyez `/start`).
4. Envoyez la commande :
   ```text
   /newbot
   ```
5. `@BotFather` vous demande : *"Alright, a new bot. How are we going to call it?"*  
   → Envoyez le **nom du magasin** (ex. `Boutique Ali Publisher`).
6. `@BotFather` vous demande : *"Good. Now let's choose a username for your bot. It must end in `bot`."*  
   → Envoyez un identifiant unique sans espaces finissant par `bot` (ex. `boutique_ali_p ub_bot`).
   *(Si le nom est déjà pris, ajoutez un chiffre ou `_dz_bot`.)*
7. `@BotFather` répond avec un message contenant :  
   `Use this token to access the HTTP API:`  
   `1234567890:AAHxxxxxxxxxxxxxxxxxxxxxxxxxxxxx`  
   → Copiez cette ligne : c’est votre **`TELEGRAM_TOKEN`**.
8. *(Optionnel — pour personnaliser le bot avec le logo du magasin)* :
   - Envoyez `/setuserpic` → choisissez le bot → envoyez la photo du logo du client.

---

## Étape 2 — Récupérer l’identifiant Telegram du gérant (`TELEGRAM_CHAT_ID`)

⚠️ Cette étape doit être faite **depuis le téléphone / compte Telegram du gérant** (la personne qui va envoyer les photos au bot).

### Méthode A (la plus rapide avec `@userinfobot`)
1. Sur le téléphone du gérant, ouvrez Telegram et cherchez le nouveau bot créé à l’étape 1 (`@boutique_ali_pub_bot`), puis cliquez sur **Démarrer** (`/start`).
2. Cherchez ensuite **`@userinfobot`** dans Telegram et cliquez sur **Démarrer** (`/start`).
3. Il répond immédiatement avec un bloc contenant `Id: 5352875701` (un nombre de 9 à 10 chiffres).  
   → Copiez ce nombre : c’est **`TELEGRAM_CHAT_ID`**.

### Méthode B (si `@userinfobot` ne répond pas)
1. Sur le téléphone du gérant, envoyez `bonjour` au nouveau bot du magasin.
2. Sur votre navigateur, ouvrez l’URL suivante (en remplaçant `VOTRE_TELEGRAM_TOKEN` par le token de l’étape 1) :
   ```text
   https://api.telegram.org/botVOTRE_TELEGRAM_TOKEN/getUpdates
   ```
3. Dans le texte JSON affiché, cherchez `"chat":{"id":5352875701,...}`.  
   → Ce nombre est **`TELEGRAM_CHAT_ID`**.

---

## Étape 3 — Vérifier Facebook & Instagram du client et trouver `FACEBOOK_PAGE_ID`

Connectez-vous au compte **Facebook** qui est **Administrateur** de la Page du magasin :

1. **Passer Instagram en compte Professionnel** *(si ce n’est pas déjà fait)* :
   - Sur le téléphone du client, ouvrez **Instagram → Profil → Menu (☰) → Type de compte et outils → Passer à un compte professionnel** (*Entreprise* ou *Créateur*).
2. **Lier Instagram à la Page Facebook** :
   - Sur PC, ouvrez la **Page Facebook du magasin** (basculez sur le profil de la Page).
   - Allez dans **Paramètres → Comptes associés → Instagram**.
   - Si le compte Instagram n’y apparaît pas, cliquez sur **Associer un compte** et connectez-vous à l’Instagram du client.
3. **Récupérer `FACEBOOK_PAGE_ID`** :
   - Sur la Page Facebook du magasin, cliquez sur l’onglet **À propos → Transparence de la Page**.
   - Tout en haut, copiez le nombre **ID de la Page** (ex. `655961027607726`).  
   → C’est votre **`FACEBOOK_PAGE_ID`**.

---

## Étape 4 — Créer l’App Meta et le Token permanent (`FACEBOOK_PAGE_ACCESS_TOKEN`)

Cette étape permet d’obtenir un **token qui n’expire jamais** (`Expiration : Jamais`).

### 4.1. Créer l’App Meta sur le compte du client
1. Allez sur **`https://developers.facebook.com/`** (connecté avec le compte Facebook du client).
2. Cliquez sur **Mes applications** (en haut à droite) → **Créer une application**.
3. Si demandé, choisissez le type / cas d’utilisation **Autre → Entreprise (Business)**, donnez un nom (ex. `Social Publisher Magasin`), sélectionnez le **Portefeuille Business** du magasin s’il existe, puis créez l’application.

### 4.2. Créer un *System User* dans Meta Business Suite
1. Ouvrez **`https://business.facebook.com/settings/`** (sélectionnez le Business Manager du magasin).
2. **Associer l’App** :
   - Menu de gauche : **Comptes → Apps**.
   - Si votre app n’est pas dans la liste, cliquez sur **Ajouter → Associer un ID d’app** et collez l’ID de l’app créée au 4.1.
3. **Créer l’Utilisateur Système** :
   - Menu de gauche : **Utilisateurs → Utilisateurs système**.
   - Cliquez sur **Ajouter** (acceptez les conditions si c’est la 1ʳᵉ fois).
   - Nom : `social-publisher` | Rôle : **Administrateur** → **Créer un utilisateur système**.
4. **Attribuer la Page et l’App à cet utilisateur** :
   - Sélectionnez `social-publisher` puis cliquez sur **Attribuer des ressources** (*Assign Assets*).
   - Dans **Pages** : cochez la Page du magasin et activez **Contrôle total** (*Tout gérer*).
   - Dans **Apps** : cochez l’App Meta et activez **Gérer l’app**.
   - Cliquez sur **Enregistrer les modifications**.

### 4.3. Générer le Token permanent (`Jamais`)
1. Toujours sur l’utilisateur `social-publisher`, cliquez sur **Générer un nouveau token**.
2. Sélectionnez votre **App Meta**.
3. Pour l’expiration, cochez **Jamais (`Never`)**.
4. Cochez obligatoirement ces **5 permissions** :
   - `pages_show_list`
   - `pages_read_engagement`
   - `pages_manage_posts`
   - `instagram_basic`
   - `instagram_content_publish`
5. Cliquez sur **Générer un token** et copiez ce token (`SYSTEM_USER_TOKEN`).

### 4.4. Récupérer le vrai **Page Access Token**
1. Ouvrez dans votre navigateur (en remplaçant `SYSTEM_USER_TOKEN`) :
   ```text
   https://graph.facebook.com/v27.0/me/accounts?fields=id,name,access_token&access_token=SYSTEM_USER_TOKEN
   ```
2. Dans la réponse JSON, repérez l’objet contenant l’ID de la Page du client et copiez son **`access_token`**.  
   → C’est votre **`FACEBOOK_PAGE_ACCESS_TOKEN`**.
3. *(Vérification recommandée)* : collez ce token sur `https://developers.facebook.com/tools/debug/accesstoken/` → cliquez sur **Déboguer** :
   - **Type** doit afficher **`Page`**
   - **Expiration** doit afficher **`Jamais`**
   - **Portées** doit contenir les 5 permissions ci-dessus.

---

## Étape 5 — Récupérer `INSTAGRAM_ACCOUNT_ID`

1. Ouvrez dans votre navigateur (avec les valeurs des étapes 3 et 4) :
   ```text
   https://graph.facebook.com/v27.0/FACEBOOK_PAGE_ID?fields=instagram_business_account&access_token=FACEBOOK_PAGE_ACCESS_TOKEN
   ```
2. La réponse ressemble à :
   ```json
   {
     "instagram_business_account": {
       "id": "17841475540912069"
     },
     "id": "655961027607726"
   }
   ```
3. Copiez la valeur `"id"` à l’intérieur de `"instagram_business_account"`.  
   → C’est votre **`INSTAGRAM_ACCOUNT_ID`**.

*(Si `"instagram_business_account"` n’apparaît pas, revenez à l’étape 3.2 : Instagram n’est pas encore lié à la Page Facebook ou n’est pas en mode Professionnel.)*

---

## Étape 6 — Installer le logiciel et créer le `.env` sur le PC du client

### Sur Windows
1. Créez un dossier `C:\SocialPublisher\`.
2. Copiez **`SocialPublisher.exe`** dedans.
3. Créez le fichier **`.env`** dans `C:\SocialPublisher\` :
   - Ouvrez le **Bloc-notes** (Notepad), collez vos valeurs :
     ```env
     TELEGRAM_TOKEN=1234567890:AAH...
     TELEGRAM_CHAT_ID=5352875701

     FACEBOOK_PAGE_ID=655961027607726
     FACEBOOK_PAGE_ACCESS_TOKEN=EAA...

     INSTAGRAM_ACCOUNT_ID=17841475540912069

     GRAPH_API_VERSION=v27.0
     ```
   - Cliquez sur **Fichier → Enregistrer sous** :
     - Dossier : `C:\SocialPublisher\`
     - **Type** : sélectionnez **`Tous les fichiers (*.*)`** *(très important !)*
     - **Nom du fichier** : `.env`
   - Vérifiez dans l’explorateur Windows que le fichier s’appelle bien `.env` et **pas** `.env.txt`.

### Sur Mac
1. Créez un dossier `~/SocialPublisher/`.
2. Copiez **`SocialPublisher`** et le fichier **`.env`** dedans.
3. La 1ʳᵉ fois dans le Terminal :
   ```bash
   cd ~/SocialPublisher
   chmod +x SocialPublisher
   xattr -d com.apple.quarantine SocialPublisher
   ```

---

## Étape 7 — Tester en direct avec le client

1. Lancez **`SocialPublisher.exe`** (double-clic sur Windows) ou **`./SocialPublisher`** (sur Mac).
2. La console doit afficher : `Social Publisher V1 started` *(sans erreur)*.
3. Sur le Telegram du gérant :
   - Envoyez `/start` → le bot doit répondre `🚀 Social Publisher V1 actif !`.
   - Envoyez **1 photo** → cochez `Feed` + `Story` + `Facebook` + `Instagram` → cliquez **`🚀 Publier`**.
   - Vérifiez que les 4 publications apparaissent bien sur la Page Facebook et le compte Instagram du magasin.

---

## Étape 8 — Automatiser sur le PC du magasin (24h/24)

1. **Désactiver la mise en veille** :
   - **Windows** : *Paramètres → Système → Alimentation et batterie → Écran et veille* → Mettre le PC en veille : **Jamais**.
2. **Démarrage automatique quand le PC s’allume** :
   - **Windows (méthode simple)** :
     1. Clic droit sur `SocialPublisher.exe` → **Créer un raccourci**.
     2. Appuyez sur `Win + R`, tapez `shell:startup` et appuyez sur **Entrée**.
     3. Déplacez le raccourci dans ce dossier `Démarrage`.
   - **Windows (méthode pro en service arrière-plan)** : utilisez **NSSM** (`nssm install SocialPublisher C:\SocialPublisher\SocialPublisher.exe`) pour qu’il tourne sans fenêtre visible et redémarre tout seul en cas de crash.
   - **Mac** : lancez via `caffeinate -i ./SocialPublisher` ou un fichier `LaunchAgent` dans `~/Library/LaunchAgents/`.
