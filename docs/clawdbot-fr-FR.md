# OpenClaw 2026.12.13 — Guide de mise à jour, de sauvegarde, de restauration et de retour à la version précédente

Nécessite Olares 1.12.8 ou une version ultérieure. Avec 1.12.7, mettez d’abord Olares à jour pour recevoir cette version.

**Vos données d’origine restent intactes, même si la migration échoue.** La nouvelle version utilise une copie distincte. Les nouvelles conversations et modifications ne sont pas synchronisées vers l’ancienne version. Supprimer les données lors de la désinstallation peut effacer les deux copies.

**Avant la mise à jour**
Dans Fichiers, ouvrez `Data/clawdbot/`. Tous les chemins ci-dessous partent de ce dossier. Sauvegardez toutes les données de l’application en dehors de ce dossier. Conservez vos réglages et l’ancien programme d’installation en lieu sûr. Prévoyez de la place pour les deux copies. Mettez à jour l’installation principale, puis chaque clone séparément. Pour chaque clone, utilisez le dossier portant son propre identifiant sous `Data/`.

**Au premier démarrage**
L’application accède à `config/` en lecture seule. Elle copie dans `agent/live/` les éléments compatibles du profil par défaut, dont les conversations, la mémoire, les fichiers de travail, les identifiants, les tâches planifiées et les compétences personnalisées. Si le nouveau profil existe déjà, l’import est ignoré. Les canaux et tâches compatibles conservent leur état et peuvent reprendre immédiatement. Vérifiez les anciennes conversations, les éléments suspendus et les conflits. Envoyez un message de test avec `default-chat`.

**Si la migration semble incomplète**
Ouvrez `migration/result.json` et consultez `status`.

- `VERIFYING` indique que la vérification est en cours. Consultez à nouveau le rapport un peu plus tard. `IMPORTED` confirme la réussite de l’import. `historyStatus` = `NO_DATABASE` signale l’absence de base de données d’historique. Les autres données peuvent être transférées.
- En cas de `REJECTED`, conservez les originaux et consultez `reason`. Libérez de l’espace si nécessaire. Si vous dépassez les limites, faites une sauvegarde externe avant de déplacer temporairement les fichiers volumineux ou excédentaires hors de l’espace de travail. Prévoyez au maximum 1 GiB et 20 000 entrées, métadonnées comprises. Une fois la cause corrigée, arrêtez et relancez l’application, puis relisez le rapport. Au démarrage, l’application vérifie l’espace libre et l’intégrité de la base. Si elle rejette la copie lors de la validation, laissez `agent/rejected/` intact.
- Si la base de données présente une erreur, si le rapport reste introuvable, si `FRESH` apparaît malgré vos anciennes données ou si le nouvel essai échoue, gardez l’application installée. Ne supprimez ni la base ni ses journaux. Communiquez uniquement l’état et le motif au responsable de l’application, jamais vos clés ou sauvegardes.

**Revenir à l’ancienne version de l’application**
Si vous avez des clones, conservez l’installation principale et tous les clones. Demandez au responsable un paquet de restauration sur place qui préserve les identifiants. Il n’est pas inclus dans cette mise à jour. Ne recréez pas les clones.

Suivez ces étapes uniquement pour une installation autonome sans clones.

1. Sauvegardez les nouvelles données et vos réglages. Vérifiez que vous disposez de l’ancien programme d’installation et qu’il fonctionne.
2. Lors de la désinstallation, choisissez de conserver les données de l’application. En cas de doute, annulez.
3. Réinstallez l’ancien paquet, rétablissez les réglages si nécessaire et vérifiez une ancienne conversation. Les changements effectués dans la nouvelle version restent séparés.

**Autres changements**
Ouvrez **OpenClaw CLI** sur le bureau Olares. Ce terminal privé exécute Bash dans le conteneur de l’application et permet de modifier les réglages, de lire les identifiants et d’installer des extensions. Exécutez uniquement des commandes fiables. Pour discuter, ouvrez OpenClaw. Vérifiez les anciens liens du terminal, les adresses de l’API, l’authentification et les scripts. Les outils s’exécutent par SSH dans `sandbox/` sans privilèges root. L’accès à Home et External est facultatif.

Vérifiez l’association WhatsApp et les réglages de Slack et Feishu. Les dossiers `node/`, `brew/` et `docker/` restent en place. Les outils, images et volumes ne sont pas importés. Seuls les clients Docker, Buildx et Compose sont fournis, sans moteur intégré ni montage du socket de l’hôte.

**Opérations facultatives qui conservent la nouvelle version**
Dans Fichiers, créez un fichier de texte brut sans extension `.txt`. Faites une seule demande par redémarrage et vérifiez le résultat.

- **Exporter le nouveau profil.** Écrivez `backup` dans `migration/backup`. Après le redémarrage, vérifiez que `migration/backup.json` indique `BACKED_UP`. Conservez une copie sécurisée du ZIP désigné par `archive` hors de l’application. Il contient des identifiants confidentiels. Il exclut le bac à sable, les clés d’identité SSH et les réglages de l’application. Gardez aussi votre sauvegarde complète. L’export est limité à 19 999 fichiers ordinaires et à 1 GiB au total.
- **Restaurer le ZIP sur la même installation.** Laissez le ZIP d’origine dans `migration/` et conservez le rapport d’export correspondant. Dans le nom de fichier `migration/restore-HASH` et son contenu `restore HASH`, remplacez `HASH` par la valeur complète de `sha256` dans `migration/backup.json`. Après le redémarrage, vérifiez `RESTORED` et le nouvel identifiant `operation` dans `migration/restore.json`. Chaque restauration nécessite de la place pour une copie distincte du profil précédent sous `agent/`. Le nom du dossier figure dans `saved`.
- **Annuler l’import et repartir avec un profil vide.** Faites d’abord une sauvegarde. Dans le nom de fichier `migration/rollback-ID` et son contenu `rollback ID`, remplacez `ID` par la valeur complète de `id` dans `migration/result.json` après l’import réussi. Après le redémarrage, vérifiez que ce rapport indique `ROLLED_BACK`. Le profil importé reste dans `agent/rolled-back/`.

En cas de demande incorrecte, en double ou incompatible, consultez `migration/request-error.json`. Les fichiers refusés sont renommés `rejected-…`. Corrigez le problème et envoyez une seule nouvelle demande. Si le changement est interrompu, conservez tous les fichiers et redémarrez pour reprendre.

Après avoir annulé un import, vous pouvez restaurer le ZIP de ce même import sur la même installation. `saved` identifie le profil vierge et ses modifications ultérieures, `retained` le profil importé conservé lors de l’annulation. Vérifiez la nouvelle valeur de `operation`.

`review` recense les canaux, tâches et compétences. `index` indique la position à partir de 1 dans `.migration-review/index.json` à l’intérieur du ZIP. Gardez le ZIP et les réglages confidentiels.
