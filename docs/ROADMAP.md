# Entwicklungsroadmap

Die Phasen bauen auf der [Zielarchitektur](ARCHITECTURE.md) auf. Jede Phase benennt ein überprüfbares Ergebnis. Die Reihenfolge definiert fachliche Abhängigkeiten. Frühe, isolierte Machbarkeitsprüfungen für den Cloud-Roundtrip können die späteren Entscheidungen vorbereiten. Diese Dokumentation allein schließt Phase 0 nicht ab.

## 0. Architektur und technische Qualitätssicherung

**Stand** Gemeinsamer Kern, CI-Jobs und ZIP-Paketierung implementiert. Die lokale Suite prüft reproduzierbare ZIPs, Installation und native Dateiübertragung in beide virtuellen Exportordner. Die Smart-Export-Integration prüft die Auswahl und fehlgeschlagene Jobabschlüsse mit ersetzten GUI-Grenzen. Ein interaktiver Calibre-Lauf und eine GitLab-Pipeline bleiben separate Abnahmen.

**Lieferumfang.** Architekturgrenzen und offene Entscheidungen dokumentieren. Plugin-Paketierung und unterstützte Calibre-Versionen festlegen. CI-Tests und separate Build-Artefakte für alle drei Plugins einrichten. Bestehende README-Aussagen mit der CI-Konfiguration abgleichen.

**Abnahme.** Unit-Tests, zwei reproduzierbare ZIP-Builds und Installation der drei ZIPs in einer isolierten Calibre-Umgebung sind nachgewiesen. Paper Pro und Move bestehen je einen Export-Smoke-Test. EPUB-Vorrang, MOBI beziehungsweise AZW3 mit zusätzlichem PDF, PDF-Rückfall, Originalformate und ein Fehlerfall beim Jobabschluss sind abgedeckt. Plattformen und Calibre-Versionen sind im Prüfergebnis benannt. Öffentliche Veröffentlichung setzt eine geklärte Lizenz voraus.

## 1. Bibliotheksinventarisierung

**Stand** Implementiert als `python3 -B -m remarkable_tools inventory`. Der [README-Abschnitt](../README.md#library-inventory) dokumentiert Optionen, Ausgabe, Rückgabecodes und Grenzen. Temporäre Calibre-Bibliotheken decken lokale Erkennung, gleichlautende numerische IDs, Pfadwechsel, Kopiekonflikt, Formathashes und unveränderte Quelldaten ab. Die Live-Verifikation in Linux steht aus.

**Lieferumfang.** Lesender Adapter mit Inventar aus Bibliothekskennung, Buch-ID, Formaten, Metadaten und Revisionen. Verhalten bei Verschieben, Kopieren und Nichterreichbarkeit dokumentieren.

**Abnahme.** Zwei Testbibliotheken mit derselben numerischen Buch-ID liefern getrennte Einträge. Ein Pfadwechsel folgt der dokumentierten Identitätsregel. Eine Kopie wird als eigenständige Bibliothek erkannt oder explizit zur Identitätsklärung vorgelegt. Lesefehler erscheinen pro Bibliothek oder Buch. Ein erneuter Lauf mit gleichem Eingang liefert dasselbe Inventar und verändert keine Bibliotheksdaten.

## 2. Bibliografische Metadatenrecherche

**Stand** Der lesende CLI-Befehl `metadata-lookup` verwendet ein bestehendes Inventar und fragt Open Library per ISBN ab. Er gibt Feldvorschläge mit Bestand und Herkunft aus. Weitere Quellen und Suche über Titel und Autor stehen aus.

**Lieferumfang.** Austauschbare Quellen, Normalisierung und Vorschläge pro Feld für Ausgabentreffer über ISBN, weitere Kennungen oder Titel und Autor. Herkunft und Ausgangswert bleiben sichtbar. Die Recherche ist ohne aktivierten KI-Provider ausführbar.

**Abnahme.** Testfälle für korrekten ISBN-Treffer, abweichende Auflage oder Sprache, widersprüchliche Quellen sowie Timeout und Quellenausfall liefern unterscheidbare Ergebnisse. Ein Vorschlagslauf bewahrt sämtliche Bibliothekswerte. Adapter-Integration mit mindestens einer ausgewählten Quelle ist geprüft.

## 3. KI-Inhaltsanalyse und Taxonomie

**Stand** Ein lesender Ollama-Pilot mit `qwen3:8b` und 30 Calibre-Büchern ist gelaufen. Von 46 Antworten waren 45 schema-konform. Bei 11 von 15 auswertbaren Vergleichspaaren änderte zusätzlicher Beschreibungstext das Tag-Set. Das belegt einen Einfluss des Textes und noch keine fachlich bessere Zuordnung. Der Pilot enthielt deutsche, englische und französische Metadaten. Eine arabische Stichprobe mit Beschreibung steht aus. Die [breiten Genre-Kandidaten](../remarkable_tools/genre_tags.json) lassen sich für weitere Vorschlagsläufe zuschalten.

**Lieferumfang.** Extraktion aus EPUB, PDF, MOBI und AZW3. Scans als OCR-Bedarf melden und eine Erweiterung für spätere OCR vorsehen. Versionierte Taxonomie mit Knoten-IDs, Hierarchie, Synonymen und lokalisierten Benennungen. Kategorien und ergänzende Schlagwörter zusammen mit Belegen vorschlagen. Adapter für Ollama, OpenAI und OpenAI-kompatible APIs.

**Abnahme.** Die vier Formate und Deutsch, Englisch, Französisch sowie Arabisch sind durch repräsentative Testdaten abgedeckt. Ein Scan wird korrekt als OCR-Fall ausgewiesen. Umbenennung und Verschiebung eines Taxonomieknotens erhalten dessen ID. Alle Provider erfüllen dieselben Vertragstests. Ergebnisse dokumentieren die tatsächlich live geprüften Provider. Schemafehler und unbekannte Knoten werden erkannt. Bei deaktivierter oder fehlender Freigabe verlässt kein Buchtext die lokale Umgebung über einen externen KI-Adapter.

## 4. Automatische Metadatenpflege

**Lieferumfang.** Änderungspläne für bibliografische Felder, Kategorien und Tags. Freigabe und Anwendung über Calibre-Schnittstellen. Vorher-Zustand, Änderungsprotokoll und konfliktbewusste Rücknahme.

**Abnahme.** Dry-Run und Anwendung beschreiben dieselben geplanten Änderungen. Ein unveränderter zweiter Lauf erzeugt keine weiteren Schreiboperationen. Manuelle Werte und Tags bleiben erhalten. Simulierte Teilausfälle sind pro Buch nachvollziehbar. Rollback stellt den gesicherten Stand wieder her und meldet anschließend manuell geänderte Felder als Konflikte.

## 5. Duplikaterkennung

**Stand** Eine Calibre-GUI-Prüfung ist im Smart-Export-Menü verfügbar. Sie zeigt Gruppen anhand normalisiertem Titel/Autor oder identischem Format-Hash samt Treffergrund. Ausgewählte Datensätze lassen sich nach Bestätigung in Calibres Papierkorb verschieben. Beim Zusammenführen bestimmt das aktuelle Buch explizit das Ziel; fehlende Formate, Metadaten und Zusatzdateien werden ergänzt. Vorhandene Zielformate werden nicht überschrieben; Quellbücher wandern nach Bestätigung in den Papierkorb. Kandidaten werden heuristisch erzeugt und müssen fachlich geprüft werden. Der lokale Calibre-Smoke-Test deckt die Kandidatenerkennung auf einer isolierten Bibliothek ab; GUI-Aktionen und Fehler während eines mehrstufigen Merge-Laufs sind noch nicht integriert getestet.

**Lieferumfang.** Bibliotheksübergreifende Kandidatengruppen auf Datei-, Ausgabe- und Werkebene mit Evidenz und Prüfstatus.

**Abnahme.** Ein beschrifteter Testbestand unterscheidet bytegleiche Dateien, dieselbe Ausgabe in mehreren Formaten, Neuauflagen, Übersetzungen und zufällige Titelgleichheit. Trefferqualität wird je Ebene anhand des Korpus berichtet. Kandidaten bleiben überprüfbar. Die Erkennung verändert weder Bibliotheksdaten noch Zuordnungen.

## 6. Cloud-Anbindung

**Stand** Der Rust-Adapter liest das Cloud-Inventar und lädt die Originaldatei anhand von Ordner-UUID, Dokument-ID und Revision herunter. Ein ausdrücklich freigegebener Live-Pilot im isolierten Ordner `Calibre-Sync-Test` hat je ein synthetisches EPUB und PDF mit Dokument-Tag erstellt und bytegleich zurückgeladen. Das Inventar außerhalb des Testordners blieb unverändert. Die Calibre-Geräteansicht, der bestätigte Cloud-Import, exakte Hash-Verknüpfungen und der Export ausdrücklich ausgewählter Bücher sind implementiert und lokal isoliert geprüft. Der neue reguläre Upload-Befehl ist noch nicht gegen die Live-Cloud verifiziert und darf bis zum isolierten Test nicht im Produktionsordner verwendet werden.

**Lieferumfang.** Vorhandene Werkzeuge bewerten und Cloud-Adapter isolieren. Lesender Zugriff auf ein separates Testkonto. Bei ausreichender Unterstützung einen kontrollierten Upload eigenständiger Testdokumente nachweisen. Fähigkeitsmatrix für Lesen, Revisionen, Ordner, Tags, Schreiben, Anmerkungen und Leseposition erfassen.

**Abnahme.** Anmeldung, Inventar, Zugriff auf Testrevisionen und Verhalten bei abgelaufenen Zugangsdaten sind nachvollziehbar geprüft. Vorhandene Ordner und Tags bleiben erhalten. Die Fähigkeitsmatrix nennt Versionen und Prüfbedingungen. Schreiboperationen bleiben auf nachgewiesene Fähigkeiten begrenzt. Ohne tragfähige Schnittstelle bleibt der Synchronisationspfad offen und der lokale Export nutzbar.

## 7. Bidirektionale Synchronisation

Calibre ist die führende Bibliothek. Ein Abgleich importiert aktive EPUB- und PDF-Dokumente im ausgewählten Cloud-Ordner nach Calibre, wenn sie dort fehlen. Nur ausdrücklich in Calibre ausgewählte Bücher werden zur Cloud übertragen. Dauerhafte Verknüpfungen verwenden Cloud-Dokument-ID und Calibre-Buch-UUID; Hashes, Revisionen und Calibres Duplikaterkennung schützen vor falscher Zuordnung, Dubletten und Überschreiben. Eindeutige Aktionen laufen weiter, während konkrete Zuordnungskonflikte pro Buch ausgelassen werden. Tag-Abgleich kann auf verifizierten Links laufen; unverknüpfte und veraltete Bücher werden ausgelassen.

**Stand** Der zuvor verfügbare Tag-Abgleich umfasste 46 eindeutige Hash-Zuordnungen aus 160 aktiven Cloud-Büchern. Die Calibre-Gerätemarkierung zeigte 19, weil sie diese Zuordnung noch nicht verwendete. Die aktuelle Arbeitsversion entdeckt eindeutige Hash-Zuordnungen erneut, speichert sie bibliotheksbezogen und verwendet Calibres Titel/Autoren für die Geräteansicht. Sie plant und bestätigt den Import fehlender Cloud-Bücher sowie den Export ausdrücklich ausgewählter Calibre-Bücher mit Tags. Mehrdeutige Fälle können offen bleiben, als separate Bücher importiert, zu bestehenden Calibre-Büchern verknüpft oder als zusätzliches Format übernommen werden; vor Schreibzugriffen werden Revisionen und Zielzuordnungen geprüft. Konfliktfälle werden pro Buch ausgewiesen und automatisch aus der aktuellen Aktion ausgelassen; gültige Aktionen laufen weiter. Nach dem Import aktualisiert derselbe Dialog Inventar und Vorschau. Tag-Abgleich kann die verifizierten Links verarbeiten und lässt unverknüpfte oder veraltete Bücher aus. Unit- und isolierte Calibre-Integrationstests laufen lokal; die Abnahme des manuellen GUI-Prüfpfads und der Live-Upload gegen das separate Testkonto stehen noch aus.

**Lieferumfang.** Persistente Dokumentzuordnung, Abgleich in beide Richtungen, Feldverantwortung, Dry-Run, Konfliktbehandlung und Wiederanlauf. Profilbezogene Dokumentrevisionen für Paper Pro und Move berücksichtigen.

**Stand** Der optionale Calibre-Hintergrundauftrag lädt das zwischengespeicherte Inventar des Gerätetreibers, importiert neue EPUB-/PDF-Dateien, verknüpft eindeutige SHA-256-Treffer und ergänzt fehlende Formate, ohne vorhandene Formate zu ersetzen. Mehrdeutige Fälle, Downloadfehler (bis zu fünf Wiederholungen im Adapter) und Größenlimits werden protokolliert und übersprungen; jeder Lauf hat einen geschützten Bericht. Der automatische Start ist opt-in und standardmäßig aus. Cloud→Calibre läuft automatisch; Calibre→Cloud bleibt auf ausdrücklich ausgewählte Bücher beschränkt. Isolierte Calibre- und Rust-Tests bestehen. Ein Live-Lauf gegen den produktiven Cloud-Ordner und Verhalten nach Cloud-Änderungen sind damit nicht nachgewiesen.

**Abnahme.** Zwei Gerätefassungen eines Buches behalten ihre vorgesehenen Zuordnungen. Umbenennung und Verschiebung führen zu keiner Dublette. Unveränderte Wiederholung erzeugt keine Mutation. Ein simulierter Abbruch nach Upload erzeugt beim Wiederanlauf keinen zweiten Upload. Gleichzeitige Änderungen und entfernte Objekte werden als Konflikte sichtbar. Bestehende Cloud-Tags und Ordner bleiben erhalten. Automatische Löschungen und riskante Ersetzungen annotierter Dokumente sind ausgeschlossen.

## 8. Anmerkungen und Lesefortschritt

**Stand** Der manuell startbare Calibre-Auftrag liest für explizit verknüpfte EPUB-/PDF-Revisionen den letzten Seitenindex sowie Textmarkierungen und prüft die lokale Datei per SHA-256. Das Cloud-Inventar enthält jetzt zusätzlich den optionalen Zeitpunkt des letzten Öffnens; ein vergleichbarer, feldbezogener Calibre-Zeitstempel und eine Konfliktauflösung daraus fehlen noch. Calibre speichert den Lesestand in einer eigenen Textspalte und archiviert Textmarkierungen revisionsbezogen als HTML und JSON unter den Calibre-Zusatzdateien. EPUB-Positionen werden nur als ungefähre Prozentangabe gezeigt, da keine Calibre-CFI-Entsprechung vorliegt. Für ausgewählte Bücher gibt es einen Dry-Run mit Bestätigung und revisions-/hashgeprüfte Rückübertragung der letzten Seite sowie additiver Textmarkierungen mit Ankern und Geometrie; vorhandene Cloud-Markierungen werden nicht gelöscht. Freihandstriche werden nur archiviert, nicht zurückgeschrieben. Live-Tests auf Paper Pro/Move bleiben offen; der Rückweg darf bis dahin nur manuell in einem isolierten Testordner erprobt werden.

**Lieferumfang.** Revisionsgebundene Erfassung und Wiederherstellung von Anmerkungen und Lesepositionen für die nachgewiesenen Adapterfähigkeiten. Archivierte sichtbare Annotationen und editierbare Stiftstriche getrennt ausweisen.

**Abnahme.** Live-Roundtrips für EPUB und PDF auf Paper Pro und Move protokollieren Geräte- und Softwareversionen, Cloud-ID, Dokumentrevision, Editierbarkeit und Lesestelle. Neustart, erneuter Abgleich, Offline-Konflikt und geänderte Paginierung sind geprüft. Die Ergebnis-Matrix benennt jede unterstützte Kombination und schützt die Originalrevision bei fehlendem Nachweis.

Der optionale automatische Tag-Abgleich ergänzt neue Tags anhand des zuletzt manuell bestätigten gemeinsamen Stands in beide Richtungen. Er verarbeitet nur bereits bestätigte Buchzuordnungen und prüft beim Cloud-Schreibauftrag zusätzlich den Hash der Cloud-Originaldatei. Entfernte Tags, nicht unterstützte Werte und ungültige Zuordnungen werden nicht automatisch aufgelöst, sondern im jeweiligen Calibre-Auftragsbericht festgehalten. Die Einstellung ist standardmäßig aus; vor dem Aktivieren muss mindestens ein manueller Tag-Abgleich den Ausgangsstand bestätigen.

## 9. Kubernetes-Betrieb

**Lieferumfang.** Headless-Einstieg paketieren. Deklarative Bereitstellung für die gewählte Laufzeitform, persistenter Zustand, Secrets, kontrollierter Calibre-Zugriff sowie dokumentierte Sicherung und Wiederherstellung.

**Abnahme.** Ein reproduzierbarer Image-Build und ein Testdeployment führen einen Dry-Run und einen freigegebenen Lauf mit Testdaten aus. Unterbrechung und Neustart erhalten Auftragszustand und Zuordnungen. Ein Wiederherstellungstest stellt Zustand und benötigte Revisionen wieder bereit. Parallele Ausführungen verursachen keine konkurrierenden Bibliotheksschreibvorgänge. Fehler und Konflikte sind anhand von Logs oder Metriken erkennbar. Zugangsdaten erscheinen weder in Git noch in Artefakten oder Logs.

## Phasenübergreifende Freigabe

- Geändertes Verhalten mit Unit- und passenden Integrationstests abdecken. Externe Schnittstellen mit Vertragstests und gesonderten Live-Prüfungen bewerten.
- Exportregressionen, Auswirkungen auf Nutzerdaten und offene Verifikationslücken ausdrücklich festhalten.
- Wesentliche Entscheidungen als ADR dokumentieren und Architektur, Roadmap sowie Anwenderdokumentation an den tatsächlichen Stand anpassen.
