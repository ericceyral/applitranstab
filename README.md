# GuitarTab Pro

Éditeur de tablatures pour guitare avec transcription audio automatique, en temps réel ou depuis un fichier.

---

## Fonctionnalités

| Fonctionnalité | Détail |
|---|---|
| **Transcription depuis fichier** | MP3, MP4, M4A, WAV, OGG, FLAC |
| **Transcription temps réel** | Microphone ou interface audio |
| **Accordages** | 9 préréglages + saisie libre corde par corde |
| **Affichage tablature** | 6 cordes, frettes multi-chiffres, défilement automatique |
| **Édition manuelle** | Zone de texte entièrement éditable |
| **Export** | Fichier `.txt` avec en-tête d'accordage |

---

## Prérequis

- **Python** 3.9 ou supérieur
- **ffmpeg** (uniquement pour les formats MP3, MP4, M4A, OGG)

### Installer ffmpeg

| Système | Commande |
|---|---|
| macOS (Homebrew) | `brew install ffmpeg` |
| Ubuntu / Debian | `sudo apt install ffmpeg` |
| Windows | Télécharger sur [ffmpeg.org](https://ffmpeg.org/download.html) et ajouter au `PATH` |

---

## Installation

### 1. Cloner / télécharger le projet

```bash
cd AppliTransTab
```

### 2. Créer l'environnement virtuel et installer les dépendances

**macOS / Linux**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

**Windows**
```bat
python -m venv .venv
.venv\Scripts\activate.bat
pip install -r requirements.txt
```

Ou utilisez les scripts fournis :

```bash
# macOS/Linux
bash install.sh

# Windows
install_windows.bat
```

---

## Lancement

```bash
# Activer l'environnement virtuel (si pas déjà fait)
source .venv/bin/activate        # macOS/Linux
.venv\Scripts\activate.bat       # Windows

# Lancer l'application
python guitar_tab.py
```

---

## Utilisation

### 1. Choisir l'accordage

Au démarrage, une boîte de dialogue vous invite à sélectionner l'accordage.

- **Préréglage** : choisissez parmi les 9 accordages proposés (Standard, Drop D, Open G, DADGAD…)
- **Manuel** : saisissez librement la note de chaque corde au format `NomOctave`  
  Exemples valides : `E2`, `F#3`, `Bb4`, `Db2`, `G#3`

> L'accordage peut être modifié à tout moment via **Édition → Modifier l'accordage…**

### 2a. Transcription depuis un fichier audio

1. Cliquez sur **📂 Ouvrir fichier**
2. Sélectionnez votre fichier (MP3, WAV, MP4…)
3. Une barre de progression s'affiche pendant l'analyse
4. La tablature apparaît automatiquement

### 2b. Transcription en temps réel

1. Branchez votre guitare (micro ou interface audio USB)
2. Cliquez sur **⏺ Temps réel**
3. Jouez — chaque note est transcrite et ajoutée en direct
4. Cliquez sur **⏹ Arrêter l'écoute** pour terminer

### 3. Éditer la tablature

La zone de tablature est un champ texte éditable :
- Cliquez n'importe où pour placer le curseur
- Modifiez les numéros de frette directement
- Ajoutez des ornements (`h`, `p`, `/`, `\`, `~`) à la main

### 4. Exporter

Cliquez sur **💾 Exporter .txt** — un fichier texte est sauvegardé avec l'en-tête d'accordage.

---

## Raccourcis clavier

| Raccourci | Action |
|---|---|
| `Ctrl+O` | Ouvrir un fichier audio |
| `Ctrl+S` | Exporter la tablature |

---

## Architecture du code

```
guitar_tab.py          # Application principale (fichier unique)
requirements.txt       # Dépendances Python
install.sh             # Script d'installation macOS/Linux
install_windows.bat    # Script d'installation Windows
README.md              # Cette documentation
.venv/                 # Environnement virtuel (non versionné)
```

### Modules internes

| Classe | Rôle |
|---|---|
| `Tablature` | Modèle de données : stocke les colonnes, mappe MIDI → frette/corde, génère le rendu texte |
| `AudioProcessor` | Pipeline audio : chargement fichier (pydub/librosa) + boucle temps réel (sounddevice) |
| `TuningDialog` | Boîte de dialogue d'accordage avec préréglages |
| `TabDisplay` | Widget tkinter d'affichage coloré et éditable |
| `App` | Fenêtre principale, orchestration des composants |

### Pipeline de transcription (fichier)

```
Fichier audio
    └─► Chargement (pydub / librosa.load)
    └─► Séparation harmonique (librosa.effects.harmonic)
    └─► Détection d'onsets (librosa.onset.onset_detect)
    └─► Estimation de hauteur pYIN (librosa.pyin)
    └─► Médiane de hauteur par onset → MIDI
    └─► Mapping MIDI → (corde, frette)  via l'accordage
    └─► Ajout à Tablature.columns
```

### Pipeline temps réel

```
Microphone (sounddevice.InputStream)
    └─► Blocs 50 ms → queue Python
    └─► Accumulation 1,2 s de contexte
    └─► Filtre RMS (silence ignoré)
    └─► YIN rapide (librosa.yin)
    └─► Anti-rebond 350 ms
    └─► Mapping MIDI → (corde, frette)
```

---

## Algorithmes de détection de hauteur

| Mode | Algorithme | Avantage |
|---|---|---|
| Fichier | **pYIN** (probabilistic YIN) | Précision élevée, confiance par trame |
| Temps réel | **YIN** | Faible latence, adapté aux courtes fenêtres |

La séparation harmonique (`librosa.effects.harmonic`) est appliquée en amont pour réduire l'influence des bruits percussifs des cordes grattées.

---

## Limites connues

- La transcription est **monophonique** : une seule note à la fois est détectée. Les accords ne sont pas supportés nativement.
- La qualité dépend fortement de l'enregistrement : favorisez une guitare branchée directement (DI) plutôt qu'un micro ambiant.
- Les ornements (hammer-on, pull-off, bends, vibrato) ne sont pas détectés automatiquement — ajoutez-les manuellement.
- Les frettes très proches en fréquence (ex : demi-tons voisins) peuvent être confondues en cas de signal bruité.

---

## Dépendances

| Paquet | Version min. | Usage |
|---|---|---|
| `librosa` | 0.10 | Analyse audio, pYIN, YIN, onsets |
| `sounddevice` | 0.4.6 | Capture audio temps réel |
| `pydub` | 0.25.1 | Décodage MP3/MP4/M4A |
| `scipy` | 1.9 | Traitements numériques (requis par librosa) |
| `numpy` | 1.21 | Calcul vectoriel |
| `tkinter` | (built-in) | Interface graphique |

---

## Licence

Projet personnel — utilisation libre.
