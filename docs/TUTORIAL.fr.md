# Wai High-Speed Divine Words · Guide d'utilisation

Ce guide s'adresse aux animateurs sous **Windows 10 / 11 (x64)** souhaitant prévisualiser localement et rapidement leurs projets d'animation `.clip` en lecture seule avec **Wai High-Speed Divine Words**.

> **Confidentialité et sécurité des fichiers** : L'analyse, le rendu et la mise en cache s'effectuent entièrement hors ligne sur votre ordinateur. **Vos fichiers `.clip` ne sont jamais modifiés ni envoyés sur Internet.** Le cache des images rendues reste uniquement dans le dossier `out/` de l'outil.

---

## 1. Téléchargement et lancement

Choisissez l'un des deux formats sur la page [Releases](https://github.com/wsmswjy/wai-high-speed-divine-words/releases) (les deux incluent Python et le moteur de rendu — **aucune installation séparée de Python n'est requise**) :

1. **Archive portable (`...-portable.zip`)**
   - Décompressez dans le dossier de votre choix (chemins avec accents ou caractères non-ASCII pris en charge).
   - Double-cliquez sur **`run_windows.bat`** pour ouvrir la fenêtre dédiée.
2. **Installateur (`...-setup.exe`)**
   - Double-cliquez pour installer dans le répertoire de l'utilisateur courant (**sans droits administrateur**), avec raccourcis Bureau / Menu Démarrer et entrée de désinstallation Windows.
   - Pour désinstaller, passez par **Paramètres Windows → Applications → Applications installées**.

> **Avertissement Windows SmartScreen** : Ce projet est un outil personnel gratuit et open-source sans certificat commercial de signature de code. Si Windows Defender SmartScreen affiche *« Windows a protégé votre ordinateur »* au premier lancement, vérifiez l'empreinte dans `SHA256SUMS.txt` sur Releases, puis cliquez sur **Informations complémentaires → Exécuter quand même**. Téléchargez uniquement depuis la page Releases officielle.

---

## 2. Prise en main rapide (6 étapes)

### 1. Ouvrir un projet `.clip` (lecture seule)
- Cliquez sur **Ouvrir .clip** en haut à gauche (ou le bouton central sur l'écran vide) pour sélectionner votre fichier.
- Vous pouvez aussi coller le chemin du `.clip` dans le champ en haut et appuyer sur `Entrée`.
- Les projets récents apparaissent dans **Fichiers récents…** pour basculer rapidement.

### 2. Choisir la chronologie, la plage d'images et la caméra 2D
- **Plusieurs chronologies** : si le fichier `.clip` en contient plusieurs, un menu déroulant apparaît automatiquement dans la barre supérieure.
- **Prévisualisation par plage (gain de temps sur plans longs)** : indiquez les images de début et de fin (numérotées à partir de `1`, comme dans CSP) dans **Plage** puis cliquez sur **Appliquer** pour ne rendre et boucler que ce segment.
- **Caméra 2D** : cliquez sur **Caméra 2D : ON / OFF** pour activer ou désactiver les mouvements de caméra. Le rendu est recadré sur le cadre caméra / de référence de CSP.
- Pendant le rendu, la pastille en haut à droite et la barre de progression en bas indiquent l'avancement en temps réel.

### 3. Lecture et redémarrage en fin de séquence
- Cliquez sur **▶ Lecture** ou appuyez sur `Espace` pour lire / mettre en pause (`Espace` reste actif même après avoir manipulé le curseur de la chronologie).
- Prend en charge les vitesses `0.25x`, `0.5x`, `1.0x`, `1.5x`, `2.0x` ainsi que la **Pelure d'oignon**.
- **Boucle / Lecture unique** : avec **Boucle** activé, la lecture repart au début automatiquement. Sans boucle, la lecture s'arrête sur la dernière image ; un nouvel appui sur Lecture ou `Espace` relance depuis l'image 1.

### 4. Déplacer et zoomer le canevas
- **Déplacement (pan)** : maintenez simplement le **clic gauche enfoncé et faites glisser** directement sur l'image (sans touche `Espace`, même pendant la lecture).
- **Zoom** : utilisez la **molette de la souris** pour zoomer autour du curseur.
- **Réinitialiser** : **double-cliquez** sur l'image pour revenir à 100 % centré.

### 5. Régler la netteté (résolution réelle du moteur de rendu)
Le menu déroulant en bas à droite ajuste la résolution réelle produite par le moteur de rendu. Changer de niveau annule immédiatement le rendu en cours et isole les caches par résolution pour éviter tout mélange d'images :

| Niveau | Usage conseillé | Canevas standard (513–4095 px, ex. 1872×1322) | Très grand canevas (≥4096 px, ex. 7546×11786) |
|---|---|---|---|
| **Auto fluide (défaut)** | Vérification quotidienne du timing et des mouvements (le plus rapide) | Échelle `1/4` (jusqu'à 6 processus) | Échelle `1/8` (jusqu'à 6 processus) |
| **Net (2×)** | Contrôle plus fin du trait, des expressions et des contours | Échelle `1/2` (jusqu'à 4 processus) | Échelle `1/4` (jusqu'à 4 processus) |
| **Haute (lourd)** | Vérification détaillée ponctuelle (plus lent, plus de RAM) | `Natif 1.0` (rendu exact mono-processus) | **Plafond de sécurité `1/2`** (max 2 processus, évite le manque de RAM) |

> **Conseils et sécurité mémoire** :
> - Conservez **Auto fluide** au quotidien pour bénéficier de la meilleure réactivité.
> - L'indicateur (HUD) en haut à gauche affiche le mode actif, l'échelle réelle et la définition exacte en pixels (ex. `Net(1/4 · 512×288)`).
> - Sur les très grands canevas (`≥4096 px`), le mode **Haute** applique automatiquement un plafond de sécurité `1/2` avec 2 processus maximum afin d'éviter un dépassement de mémoire vive.
> - Si vous changez la netteté avant d'ouvrir un `.clip`, votre choix est mémorisé pour l'ouverture suivante.

### 6. Synchronisation avec CSP : actualisation automatique sur `Ctrl+S`
- Laissez **Suivi Ctrl+S : ON** activé (par défaut).
- Lorsque vous enregistrez dans Clip Studio Paint avec **`Ctrl+S`**, la visionneuse attend la fin d'écriture puis recharge automatiquement en conservant votre chronologie, plage, caméra et netteté.
- Cliquez sur **Actualiser** à tout moment pour forcer une relecture.

---

## 3. Raccourcis clavier et souris

| Action | Raccourci / Souris |
|---|---|
| Lecture / Pause | `Espace` (actif même si le curseur de temps est sélectionné) |
| Image précédente / suivante | `←` / `→` ou `,` / `.` |
| Première / Dernière image | `Home` / `End` |
| Déplacer le canevas | Clic gauche + glisser |
| Zoomer le canevas | Molette de la souris (centrée sur le pointeur) |
| Réinitialiser à 100 % | Double-clic sur l'image |
| Fermer le guide / la fenêtre de soutien | `Échap` (`Esc`) ou clic à l'extérieur |

> Les raccourcis de lecture sont automatiquement bloqués lorsqu'une fenêtre modale (Guide ou Soutien) est ouverte.

---

## 4. Configuration requise et FAQ

- **Configuration requise** : Windows 10 / 11 (x64) avec **Chrome** ou **Edge** installé. L'application s'ouvre dans sa propre fenêtre dédiée et arrête automatiquement le serveur local à sa fermeture.
- **Pourquoi seul le cadre caméra est-il affiché ?** Le rendu recadre sur le cadre caméra / de référence de CSP pour montrer uniquement le cadrage final, sans les marges ni repères hors champ.
- **Comment accélérer les plans très longs ?** Restez en **Auto fluide** et utilisez la **Plage** en bas pour ne rendre que la séquence en cours de retouche.
- **Légères différences visuelles avec CSP ?** Le rendu proxy privilégie la vitesse ; des contours très fins ou certains effets de calque non pris en charge peuvent légèrement différer de CSP. Passez ponctuellement en **Net (2×)** ou **Haute** pour vérifier le trait.
- **Guide intégré** : cliquez sur **? Guide** dans la barre supérieure à tout moment (aucune ouverture automatique).
