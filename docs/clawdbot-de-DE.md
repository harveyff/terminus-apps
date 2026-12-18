# OpenClaw 2026.12.13 — Anleitung zu Update, Sicherung, Wiederherstellung und Rückkehr zur alten Version

Erfordert Olares ab 1.12.8. Unter 1.12.7 müssen Sie zuerst Olares aktualisieren.

**Auch wenn die Übernahme fehlschlägt, bleiben die ursprünglichen Daten erhalten.** Die neue Version arbeitet mit einer eigenen Kopie. Neue Chats und Änderungen werden nicht in die alte Version zurückgeschrieben. Wenn Sie beim Deinstallieren die App-Daten löschen, können beide Kopien verloren gehen.

**Vor dem Update**
Öffnen Sie in Files den Ordner `Data/clawdbot/`. Alle folgenden Pfade beziehen sich darauf. Sichern Sie alle App-Daten außerhalb dieses Ordners. Bewahren Sie die Einstellungen und das alte Installationspaket sicher auf. Planen Sie Platz für beide Kopien ein. Aktualisieren Sie zuerst die Hauptinstallation und dann jeden Klon einzeln. Verwenden Sie für jeden Klon den Ordner mit seiner eigenen ID unter `Data/`.

**Nach dem ersten Start**
Die App greift nur lesend auf `config/` zu. Sie kopiert unterstützte Chats, Erinnerungen, Arbeitsdateien, Zugangsdaten, geplante Aufgaben und eigene Skills aus dem Standardprofil nach `agent/live/`. Gibt es bereits ein neues Profil, entfällt der Import. Kompatible Kanäle und Aufgaben behalten ihren Aktivierungsstatus und können sofort wieder anlaufen. Prüfen Sie alte Chats, pausierte Einträge und Konflikte. Senden Sie eine Testnachricht mit `default-chat`.

**Wenn Daten fehlen**
Öffnen Sie `migration/result.json` und prüfen Sie `status`.

- Bei `VERIFYING` läuft die Prüfung noch. Schauen Sie später erneut nach. `IMPORTED` bestätigt den Import. `historyStatus` = `NO_DATABASE` bedeutet, dass keine Verlaufsdatenbank vorhanden war. Andere Daten können trotzdem übernommen werden.
- Bei `REJECTED` behalten Sie die Originale und prüfen `reason`. Geben Sie bei Platzmangel Speicher frei. Bei Überschreitung der Grenzwerte sichern Sie die Daten extern und verschieben dann große oder überzählige Arbeitsdateien vorübergehend aus dem Arbeitsbereich. Planen Sie einschließlich Verwaltungsdaten höchstens 1 GiB und 20.000 Einträge ein. Beheben Sie die Ursache, stoppen und starten Sie die App und prüfen Sie den Bericht erneut. Beim Start werden Speicherplatz und Datenbankintegrität geprüft. Falls die App die Kopie bei der Prüfung ablehnt, lassen Sie `agent/rejected/` unverändert.
- Bei Datenbankfehlern, dauerhaft fehlendem Bericht, `FRESH` trotz vorhandener Altdaten oder erneutem Fehlschlag lassen Sie die App installiert und die Datenbank und Protokolle unverändert. Teilen Sie dem Support nur Status und Grund mit. Versenden Sie keine Schlüssel oder Sicherungen.

**Zur alten App-Version zurückkehren**
Bei Klonen müssen die Hauptinstallation und alle Klone installiert bleiben. Bitten Sie das Wartungsteam um ein Wiederherstellungspaket, das die IDs beibehält. Es ist in diesem Update nicht enthalten. Erstellen Sie die Klone nicht neu.

Die folgenden Schritte gelten nur für eine Einzelinstallation ohne Klone.

1. Sichern Sie die neuen Daten und Einstellungen. Prüfen Sie, ob das alte Installationspaket verfügbar und nutzbar ist.
2. Wählen Sie beim Deinstallieren die Option zum Behalten der App-Daten. Brechen Sie bei Unklarheiten ab.
3. Installieren Sie das alte Paket erneut, stellen Sie bei Bedarf die Einstellungen wieder her und prüfen Sie einen alten Chat. Die neueren Änderungen bleiben getrennt.

**Weitere Änderungen**
Öffnen Sie **OpenClaw CLI** auf dem Olares-Desktop. Das private Terminal führt Bash im App-Container aus und kann Einstellungen ändern, Zugangsdaten lesen und Plugins installieren. Führen Sie nur vertrauenswürdige Befehle aus. Nutzen Sie zum Chatten den OpenClaw-Hauptzugang. Prüfen Sie bisherige Terminal-Links, API-Adressen, Anmeldung und Skripte. Werkzeuge laufen per SSH ohne Root-Rechte in `sandbox/`. Der Zugriff auf Home und External ist optional.

Prüfen Sie die WhatsApp-Kopplung sowie die Einstellungen für Slack und Feishu. `node/`, `brew/` und `docker/` bleiben erhalten. Werkzeuge, Images und Volumes werden nicht übernommen. Docker, Buildx und Compose sind nur als Clients vorhanden. Es gibt keine mitgelieferte Engine und keinen eingebundenen Host-Socket.

**Optionale Schritte mit der neuen App-Version**
Erstellen Sie in Files eine reine Textdatei ohne die Endung `.txt`. Stellen Sie pro Neustart nur eine Anfrage und prüfen Sie das Ergebnis.

- **Neues Profil sichern.** Schreiben Sie `backup` in `migration/backup`. Prüfen Sie nach dem Neustart `migration/backup.json` auf `BACKED_UP`. Sichern Sie eine Kopie der unter `archive` genannten ZIP-Datei außerhalb der App. Sie enthält vertrauliche Zugangsdaten. Sandbox, SSH-Identitätsschlüssel und App-Einstellungen fehlen darin. Behalten Sie auch die vollständige Sicherung. Der Export umfasst bis zu 19.999 reguläre Dateien mit insgesamt höchstens 1 GiB.
- **ZIP in derselben Installation wiederherstellen.** Lassen Sie die ursprüngliche ZIP-Datei in `migration/` und bewahren Sie den zugehörigen Exportnachweis auf. Ersetzen Sie `HASH` im Dateinamen `migration/restore-HASH` und im Inhalt `restore HASH` durch den vollständigen Wert von `sha256` aus `migration/backup.json`. Prüfen Sie nach dem Neustart `migration/restore.json` auf `RESTORED` und eine neue Kennung unter `operation`. Jede Wiederherstellung benötigt Platz für eine eigene Kopie des vorherigen Profils unter `agent/`. Der Ordnername steht in `saved`.
- **Import rückgängig machen und mit einem leeren Profil beginnen.** Sichern Sie zuerst Ihre Daten. Ersetzen Sie `ID` im Dateinamen `migration/rollback-ID` und im Inhalt `rollback ID` durch den vollständigen Wert von `id` aus `migration/result.json` nach dem erfolgreichen Import. Prüfen Sie nach dem Neustart denselben Bericht auf `ROLLED_BACK`. Das importierte Profil bleibt unter `agent/rolled-back/` erhalten.

Bei fehlerhaften, doppelten oder unpassenden Anfragen prüfen Sie `migration/request-error.json`. Abgelehnte Dateien heißen nun `rejected-…`. Stellen Sie nach der Korrektur eine neue Anfrage. Bei Unterbrechung während des Wechsels behalten Sie alle Dateien und starten die App neu.

Nach Rücknahme des Imports lässt sich das ZIP desselben Imports in derselben Installation wiederherstellen. `saved` bezeichnet das leere Profil mit späteren Änderungen, `retained` das beim Rückgängigmachen gesicherte Importprofil. Prüfen Sie die neue `operation`.

`review` zeigt Kanäle, Aufgaben und Skills an. `index` zählt ab 1 in `.migration-review/index.json` in der ZIP-Datei. Halten Sie die ZIP-Datei und die Konfiguration vertraulich.
