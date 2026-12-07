# Projektanweisungen für remarkable-tools

Diese Anweisungen gelten für das gesamte Repository. Das [Architekturdokument](docs/ARCHITECTURE.md) beschreibt Bestand, Zielbild und offene Entscheidungen. Die [Roadmap](docs/ROADMAP.md) definiert die Abnahmekriterien je Phase.

## Arbeit im Repository

- Kommuniziere auf Deutsch, sofern der Nutzer keine andere Sprache verlangt. Halte technische Rückmeldungen präzise und interaktive Anleitungen schrittweise.
- Prüfe Git-Status und vorhandene Änderungen vor dem Bearbeiten. Erhalte fremde Änderungen. Erstelle keine Commits außerhalb des Auftrags. Push und Force-Push erfordern ausdrückliche Freigabe.
- Entwickle inkrementell entsprechend der Roadmap. Halte Dokumentation, Tests und Implementierung konsistent. Dokumentiere wesentliche Entscheidungen mit Status, Kontext, Optionen, Begründung und Folgen.
- Verwende etablierte Bibliotheken bei konkretem Bedarf und halte Abhängigkeiten optional, sofern nur ein Adapter sie benötigt.

## Architektur und Kompatibilität

- Entwickle einen modularen Python-Monolithen. Der Fachkern bleibt unabhängig von Calibre-GUI, Qt, externen Anbietern und Kubernetes. GUI, CLI und Headless-Betrieb nutzen dieselben Anwendungsfälle.
- Halte Metadata Manager und reMarkable Cloud Sync getrennt ausführbar. Verwende schmale Schnittstellen für Calibre, Konvertierung, Metadatenquellen, KI und Cloud.
- Erhalte beide Ordnertreiber unter `drivers/` und den Smart Export unter `smart-export/`. Schütze EPUB-Vorrang, die Konvertierung unterstützter Nicht-PDF-Quellen, den PDF-Rückfall und den Erhalt der Originalformate.
- Nutze stabile Bibliotheks- und Dokumentidentitäten. Behandle Dateinamen und Pfade als veränderliche Attribute.

## Sicherheit und Datenintegrität

- Biete für alle Massenoperationen einen Dry-Run ohne Änderungen an Bibliotheken, Cloud-Dokumenten oder deren bestätigtem Sync-Stand. Vorschau und Ausführung verwenden denselben Plan mit Aktualitätsprüfung vor dem Schreiben.
- Nutze Calibre-Schnittstellen für Bibliotheksänderungen. Direkte Schreibzugriffe auf `metadata.db` und automatische Löschungen sind untersagt.
- Erhalte manuell gepflegte Metadaten und Tags sowie bestehende Cloud-Tags und Ordner. Protokolliere Änderungen nachvollziehbar und sichere Metadaten vor der Anwendung für einen konfliktbewussten Rollback.
- Übertrage Buchinhalte an externe KI-Dienste nur nach ausdrücklicher Freigabe. Halte Zugangsdaten aus Git, Logs und Test-Fixtures heraus.
- Sichere annotierte Dokumentrevisionen. Gib Ersetzung oder Rücksynchronisation von Anmerkungen und Lesefortschritt erst für nachgewiesene Kombinationen aus Gerät, Format und Adapter frei.

## Verifikation

- Ergänze bei Verhaltensänderungen aussagekräftige Unit- und Integrationstests. Verwende isolierte Testbibliotheken und für Cloud-Tests ein separates Testkonto.
- Führe die passenden Prüfungen tatsächlich aus und berichte Ergebnisse, Plattform und verbleibende Lücken. Ein Mock-Test belegt keine Live-Kompatibilität.
- Bestehende Prüfbefehle sind `python3 -B -m unittest discover -s tests -v` und `python3 build.py`. Der Build erzeugt ZIPs unter `dist/`. Prüfe bei Paketierungsänderungen Inhalt, Installierbarkeit und reproduzierbare Ausgabe.
