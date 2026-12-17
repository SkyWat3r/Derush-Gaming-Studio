# Dérush Gaming Studio

Assistant Windows pour préparer le montage de vidéos de jeu dans Adobe Premiere Pro. L’interface PySide6 permet d’ordonner les rushs, de choisir la piste micro et de régler la détection des pauses. Le traitement produit une séquence XML à importer dans Premiere.

## Démarrage

1. Installer Python avec le lanceur Windows `py` et exécuter `INSTALLER.cmd` dans le dossier du projet.
2. Installer Auto-Editor séparément. Placer son exécutable `autoeditor.exe` à côté de `app.py` ou rendre la commande `auto-editor` accessible dans le PATH.
3. Exécuter `LANCER.cmd`, choisir les rushs et un dossier de sortie distinct des originaux. Pour un premier essai, utiliser une courte vidéo et désactiver l’analyse complémentaire.
4. Importer le XML dans Premiere et contrôler les raccords et les pistes sonores.

L’analyse facultative emploie faster-whisper pour la transcription et peut interroger un modèle Ollama local. Les modèles se téléchargent séparément. Les suggestions de révision aident à examiner les passages ambigus. Le dossier `premiere_panel/` contient un panneau CEP expérimental pour la couleur des plans.

## Tests

`TESTER.cmd` exécute la suite Python et écrit `VALIDATION_TESTS.txt`. Les tests avec Auto-Editor nécessitent son exécutable local. Pour le test sur un média réel, renseigner `DERUSH_TEST_VIDEO` avec le chemin d’un rush de test.

Les préférences de travail, les rushs, les transcriptions et les résultats peuvent contenir des informations personnelles. Garder les sorties hors du dépôt. Les exécutables, modèles, médias et réglages locaux ne sont pas fournis.

## Avant de partager un montage

Premiere retrouve les médias grâce aux chemins absolus inscrits dans les balises `pathurl` de `DERUSH_FINAL.xml`. Ces chemins peuvent révéler le nom du compte Windows, les dossiers et les noms de fichiers. Les marqueurs peuvent aussi contenir des extraits de parole. Le script JSX généré, les rapports, les pistes audio et le cache peuvent contenir les mêmes informations.

Conserver le dossier de résultats hors des dépôts et des dossiers partagés. Pour une démonstration publique, créer un export avec des médias fictifs dans un répertoire neutre et vérifier les chemins, les noms et les annotations avant diffusion. Garder l’original intact pour le montage.

Le fichier `.gitignore` écarte les sorties générées dans ce dépôt, même si le dossier de destination change. Il ne protège ni les fichiers déjà suivis, ni un ajout forcé, ni un envoi manuel. Le manifeste XML et le script hôte du panneau Premiere sont des fichiers source.
