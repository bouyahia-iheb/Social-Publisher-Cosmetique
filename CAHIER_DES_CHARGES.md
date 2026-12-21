# Cahier des Charges — Solution d’Automatisation de Publication Sociale (Social Publisher)

**Document à l’attention de :** [Nom du Client / Magasin]  
**Prestataire :** [Votre Nom / Entreprise]  
**Date :** Décembre 2026  

---

## 1. Objectif du projet

Mettre en place une solution automatisée permettant au gérant (et/ou à son équipe) de **publier en quelques secondes des photos de produits** sur **Facebook (Feed & Story)** et **Instagram (Feed & Story)** directement depuis **Telegram**, sans passer par des manipulations manuelles sur chaque réseau.

---

## 2. Fonctionnement & Périmètre Technique

1. **Envoi depuis Telegram (téléphone ou PC)**
   - Envoi d’**1 photo** ou d’un **album (jusqu’à 10 photos)** avec ou sans texte de description (légende).
   - Prise en charge des images compressées et des **fichiers haute qualité sans compression**.
   - Accès strictement réservé à l’identifiant Telegram autorisé du magasin.

2. **Choix interactif avant publication**
   - Le bot affiche automatiquement des boutons à cocher :
     - **Format :** `Feed` | `Story`
     - **Réseaux :** `Facebook` | `Instagram`
   - Validation en un clic via `🚀 Publier` (ou `❌ Annuler`).

3. **Traitement automatique des images**
   - **Feed :** conservation du format d’origine s’il est compatible, ou adaptation automatique aux ratios officiels (`4:5` ou `1.91:1`) sans couper le produit.
   - **Story :** mise au format vertical `9:16` (`1080×1920`) sur fond flouté esthétique afin qu’aucun détail du produit ne soit rogné.
   - **Confidentialité :** aucun stockage permanent des photos sur le PC (suppression automatique après chaque envoi).

4. **Publication groupée & protection des comptes**
   - **Plusieurs photos envoyées ensemble** = **1 seul album Facebook** + **1 seul carrousel Instagram** (+ Stories individuelles si cochées).
   - Envoi séquentiel espacé et sécurisé pour respecter les limites officielles de Meta, avec journalisation des erreurs et reprise automatique en cas de saturation temporaire.

---

## 3. Prestations incluses (Clé en main)

| N° | Tâche | Détail de la prestation |
| :-: | :--- | :--- |
| 1 | **Création & sécurisation du Bot Telegram** | Création du bot via `@BotFather`, personnalisation (nom, photo du magasin), récupération et blocage du `Chat ID` autorisé. |
| 2 | **Configuration Meta / Facebook / Instagram** | Vérification de la liaison Page Facebook ↔ Compte Instagram Professionnel, configuration Meta Business Suite, création d’un *System User* et génération du **Token d’accès permanent** (sans expiration). |
| 3 | **Fourniture du logiciel compilé** | Compilation de l’application dédiée pour **Windows (`.exe`)** ou **macOS** avec fichier de configuration `.env` séparé (code source protégé). |
| 4 | **Installation sur le PC du magasin** | Installation sur le poste serveur du magasin, configuration du **démarrage automatique** à l’allumage du PC et désactivation de la mise en veille. |
| 5 | **Tests en conditions réelles & Formation** | Test complet (1 photo, album, Feed, Story) avec le client + prise en main rapide (30 min) pour le gérant/vendeur. |

---

## 4. Prérequis à fournir par le client

- Un **PC dans le magasin** (Windows 10/11, macOS ou Linux) connecté à Internet et restant allumé pendant les heures d’utilisation *(ou choix du Pack Cloud 24h/24)*.
- Un compte **Telegram** sur le téléphone du gérant.
- Accès Administrateur à la **Page Facebook**, au **compte Instagram Professionnel** (lié à la Page) et au **Meta Business Suite** lors de la configuration initiale.

---

## 5. Limites officielles des plateformes (transparence)

- **Quota Instagram API :** Meta limite chaque compte Instagram à **100 publications via API par 24 heures glissantes** (1 carrousel = 1 unité ; 1 Story = 1 unité).
- **Disponibilité locale :** si l’option *PC du magasin* est choisie, le bot fonctionne uniquement lorsque le PC est allumé et connecté à Internet.

---

## 6. Tarification (Marché Algérien — en DZD)

### Option A — Pack Standard « PC du Magasin » *(Recommandé pour 1 boutique)*

| Désignation | Tarif (DA) |
| :--- | :---: |
| Création & configuration Bot Telegram + sécurité | 2 000 DA |
| Configuration Meta Business + Token permanent FB & IG | 4 000 DA |
| Logiciel Social Publisher (Windows `.exe` ou Mac) | 10 000 DA |
| Installation sur PC magasin + démarrage auto + formation | 2 000 DA |
| **TOTAL PACK STANDARD (Paiement unique)** | **18 000 DA** |

> *Inclus : **1 mois de garantie et d’assistance technique** à distance après livraison.*

---

### Option B — Pack Cloud 24h/24 *(Sans PC allumé en magasin)*

- **Mise en service complète + déploiement serveur Cloud :** **22 000 DA** *(paiement unique)*
- **Hébergement & maintenance mensuelle :** **1 500 DA / mois** *(ou **15 000 DA / an**)*

---

### Options complémentaires *(à la carte)*

| Option | Tarif (DA) |
| :--- | :---: |
| Ajout d’utilisateurs Telegram supplémentaires (employés / vendeurs) | 2 000 DA |
| Contrat de maintenance & mises à jour API Meta *(après le 1ᵉʳ mois)* | 1 500 DA / mois |
| Extension future **TikTok** *(Feed + notifications Story Inbox)* | 8 000 DA – 10 000 DA |

---

## 7. Délais & Modalités de paiement

- **Délai de réalisation et mise en service :** **2 à 4 jours ouvrables** (selon disponibilité des accès Meta du client).
- **Modalités de paiement :**
  - **50 %** à la commande / démarrage de la configuration.
  - **50 %** à la livraison et validation des tests en direct sur les comptes du magasin.

---

**Bon pour accord :**

| Le Client | Le Prestataire |
| :--- | :--- |
| Nom & Cachet : _______________________ | Nom & Signature : ____________________ |
| Date : ____ / ____ / 202__ | Date : ____ / ____ / 202__ |
