# 🖥️ SERVER55 — Secure Green Chat & Consensual Screen Share

> Version sécurisée, anonyme et volontaire d’un salon de discussion temps réel avec partage d’écran **consenti**.

---

## 📋 Table des matières

1. [Présentation](#présentation)
2. [Fonctionnalités](#fonctionnalités)
3. [Architecture](#architecture)
4. [Installation](#installation)
5. [Lancement rapide](#lancement-rapide)
6. [Utilisation](#utilisation)
7. [Sécurité & vie privée](#sécurité--vie-privée)
8. [Interface avancée](#interface-avancée)
9. [Dépannage](#dépannage)
10. [Licence](#licence)

---

## 🎯 Présentation

**SERVER55** est une application de chat temps réel conçue autour de trois piliers :

- **🔒 Sécurité** : communication locale ou réseau privé, pas de serveur externe, pas de capture silencieuse.
- **🌿 Green / légère** : consommation minimale, interface web simple, pas de base de données lourde.
- **👁️ Transparence** : le partage d’écran est **strictement volontaire** et visible par l’utilisateur à chaque instant.

Chaque participant choisit :
- un **pseudo** ou l’**anonymat** ;
- d’**activer** ou non sa caméra écran ;
- de **partager** ou non son écran en un clic.

---

## ✨ Fonctionnalités

### Chat
- Salon public temps réel.
- Messages texte, emoji et informations système.
- Indicateur "utilisateur en train d’écrire".
- Liste des participants connectés.
- Notifications sonores optionnelles.
- Export de l’historique de la session.

### Partage d’écran (volontaire)
- Bouton **ON/OFF** vert/rouge très visible.
- Aucune capture en arrière-plan.
- Le flux d’images est compressé (JPEG qualité 50) pour limiter la bande passante.
- Affichage en direct dans une grille dynamique sur le tableau de bord.

### Interface futuriste "Green Tech"
- Thème sombre vert néon.
- Effet matrix / terminal dans un canvas dédié.
- Statut du serveur en temps réel.
- Logs de connexion clairs.
- Responsive (s’adapte aux petits écrans).

### Administration locale
- Mot de passe administrateur configurable.
- Commandes serveur spéciales (`/kick`, `/ban`, `/clear`, `/announce`).
- Logs fichiers rotatifs.

---

## 🏗️ Architecture

```
server55/
├── server.py          # Serveur Flask + Socket.IO
├── client.py          # Lançeur du client web + capture d’écran
├── requirements.txt   # Dépendances Python
├── README.md          # Ce fichier
├── static/
│   └── (servis par Flask)
└── templates/
    └── index.html     # Interface web unique
```

- **Protocole** : WebSocket via `python-socketio` / `Flask-SocketIO`.
- **Transport fallback** : HTTP long-polling si WebSocket bloqué.
- **Capture écran** : `Pillow.ImageGrab` côté client, activée manuellement.
- **Affichage** : page HTML unique servie par Flask.

---

## 🛠️ Installation

### Prérequis

- Python **3.10+**
- `pip` à jour
- Un environnement virtuel recommandé

### Étapes

```bash
# 1. Cloner ou extraire le dossier server55
cd server55

# 2. Créer un environnement virtuel
python -m venv venv

# 3. Activer l’environnement
# Windows :
venv\Scripts\activate
# Linux / macOS :
source venv/bin/activate

# 4. Installer les dépendances
pip install -r requirements.txt
```

> 💡 Sur Linux, `Pillow` peut nécessiter les paquets système `libjpeg-dev`, `zlib1g-dev` et `python3-tk`.

---

## 🚀 Lancement rapide

### 1. Démarrer le serveur

```bash
python server.py
```

Par défaut : `http://0.0.0.0:5555`

### 2. Démarrer un client

Dans un autre terminal (même machine ou autre) :

```bash
python client.py
```

Le navigateur par défaut s’ouvre automatiquement.

### 3. Partager son écran

- Choisir un pseudo ou rester anonyme.
- Cliquer sur le bouton **📺 Partager mon écran**.
- Valider l’autorisation explicite.
- L’écran apparaît dans la grille "Screens live".

---

## 🎮 Utilisation

### Commandes chat

| Commande | Description |
|----------|-------------|
| `/help`  | Affiche l’aide |
| `/nick NouveauPseudo` | Changer de pseudo |
| `/me action` | Message d’action |
| `/status` | Affiche les statistiques serveur |

### Commandes admin (mot de passe requis)

| Commande | Description |
|----------|-------------|
| `/admin VOTRE_MOT_DE_PASSE` | Se connecter en admin |
| `/kick pseudo` | Expulser un utilisateur |
| `/announce message` | Envoyer une annonce globale |
| `/clear` | Vider le chat côté serveur |

### Configuration

Les variables d’environnement suivantes sont disponibles :

| Variable | Défaut | Description |
|----------|--------|-------------|
| `SERVER55_HOST` | `0.0.0.0` | Adresse d’écoute du serveur |
| `SERVER55_PORT` | `5555` | Port du serveur |
| `SERVER55_ADMIN_PASSWORD` | `admin123` | Mot de passe admin |
| `SERVER55_SECRET` | généré aléatoirement | Clé de session Flask |
| `SERVER55_SCREEN_QUALITY` | `50` | Qualité JPEG du partage d’écran (1-95) |
| `SERVER55_SCREEN_FPS` | `5` | Images par seconde du partage d’écran |

---

## 🔐 Sécurité & vie privée

- ❌ **Aucune capture d’écran automatique**.
- ✅ L’utilisateur doit cliquer sur un bouton pour partager.
- ✅ Un indicateur visuel clair montre quand le partage est actif.
- ✅ Arrêt immédiat du partage à la fermeture de l’onglet ou du client.
- ✅ Pas de stockage des messages sur disque (hors logs serveur optionnels).
- ✅ Les pseudos peuvent être anonymes.
- ✅ Le serveur fonctionne en réseau local ; pas d’appel à un service cloud.

---

## 🖼️ Interface avancée

L’interface web intègre :

- Un **effet matrix** animé en fond (canvas).
- Une **grille de screens** dynamique.
- Des **badges de statut** (en ligne, admin, partage actif).
- Un **panneau latéral** avec liste des utilisateurs.
- Un **terminal visuel** vert style hacker éthique.

---

## 🐛 Dépannage

| Problème | Solution |
|----------|----------|
| Le serveur ne démarre pas | Vérifier que le port 5555 est libre (`lsof -i :5555`) |
| Le client ne se connecte pas | Vérifier l’URL serveur dans `client.py` |
| Le partage d’écran est lent | Diminuer la qualité (`SERVER55_SCREEN_QUALITY=30`) ou le FPS (`SERVER55_SCREEN_FPS=2`) |
| `ModuleNotFoundError` | Réinstaller les requirements : `pip install -r requirements.txt` |
| L’effet matrix ne s’affiche pas | Vérifier que JavaScript est activé dans le navigateur |

---

## 📄 Licence

Projet pédagogique. Utilisation à des fins éthiques et légales uniquement. Le partage d’écran ne doit jamais être utilisé sans le consentement explicite de la personne concernée.

---

**Made with 💚 for ethical local collaboration.**
