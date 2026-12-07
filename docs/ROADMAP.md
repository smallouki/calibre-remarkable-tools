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

**Lieferumfang.** Bibliotheksübergreifende Kandidatengruppen auf Datei-, Ausgabe- und Werkebene mit Evidenz und Prüfstatus.

**Abnahme.** Ein beschrifteter Testbestand unterscheidet bytegleiche Dateien, dieselbe Ausgabe in mehreren Formaten, Neuauflagen, Übersetzungen und zufällige Titelgleichheit. Trefferqualität wird je Ebene anhand des Korpus berichtet. Kandidaten bleiben überprüfbar. Die Erkennung verändert weder Bibliotheksdaten noch Zuordnungen.

## 6. Cloud-Anbindung

**Stand** Der Rust-Adapter liest das Cloud-Inventar und lädt die Originaldatei anhand von Ordner-UUID, Dokument-ID und Revision herunter. Ein ausdrücklich freigegebener Live-Pilot im isolierten Ordner `Calibre-Sync-Test` hat je ein synthetisches EPUB und PDF mit Dokument-Tag erstellt und bytegleich zurückgeladen. Das Inventar außerhalb des Testordners blieb unverändert. Die Calibre-Geräteansicht, der bestätigte Cloud-Import, exakte Hash-Verknüpfungen und der Export ausdrücklich ausgewählter Bücher sind implementiert und lokal isoliert geprüft. Der neue reguläre Upload-Befehl ist noch nicht gegen die Live-Cloud verifiziert und darf bis zum isolierten Test nicht im Produktionsordner verwendet werden.

**Lieferumfang.** Vorhandene Werkzeuge bewerten und Cloud-Adapter isolieren. Lesender Zugriff auf ein separates Testkonto. Bei ausreichender Unterstützung einen kontrollierten Upload eigenständiger Testdokumente nachweisen. Fähigkeitsmatrix für Lesen, Revisionen, Ordner, Tags, Schreiben, Anmerkungen und Leseposition erfassen.

**Abnahme.** Anmeldung, Inventar, Zugriff auf Testrevisionen und Verhalten bei abgelaufenen Zugangsdaten sind nachvollziehbar geprüft. Vorhandene Ordner und Tags bleiben erhalten. Die Fähigkeitsmatrix nennt Versionen und Prüfbedingungen. Schreiboperationen bleiben auf nachgewiesene Fähigkeiten begrenzt. Ohne tragfähige Schnittstelle bleibt der Synchronisationspfad offen und der lokale Export nutzbar.

## 7. Bidirektionale Synchronisation

Calibre ist die führende Bibliothek. Ein Abgleich importiert aktive EPUB- und PDF-Dokumente im ausgewählten Cloud-Ordner nach Calibre, wenn sie dort fehlen. Nur ausdrücklich in Calibre ausgewählte Bücher werden zur Cloud übertragen. Dauerhafte Verknüpfungen verwenden Cloud-Dokument-ID und Calibre-Buch-UUID; Hashes, Revisionen und Calibres Duplikaterkennung schützen vor falscher Zuordnung, Dubletten und Überschreiben. Tag-Abgleich bleibt gesperrt, bis alle aktiven Bücher verknüpft oder als Konflikt sichtbar sind.

**Stand** Der zuvor verfügbare Tag-Abgleich umfasste 46 eindeutige Hash-Zuordnungen aus 160 aktiven Cloud-Büchern. Die Calibre-Gerätemarkierung zeigte 19, weil sie diese Zuordnung noch nicht verwendete. Die aktuelle Arbeitsversion entdeckt eindeutige Hash-Zuordnungen erneut, speichert sie bibliotheksbezogen und verwendet Calibres Titel/Autoren für die Geräteansicht. Sie plant und bestätigt den Import fehlender Cloud-Bücher sowie den Export ausdrücklich ausgewählter Calibre-Bücher mit Tags. Unit- und isolierte Calibre-Integrationstests laufen lokal; ein Live-Upload gegen das separate Testkonto und die anschließende GUI-Abnahme stehen noch aus. Die Tag-Sync-Sperre bleibt bestehen, bis alle aktiven Bücher verknüpft oder als Konflikt sichtbar sind.

**Lieferumfang.** Persistente Dokumentzuordnung, Abgleich in beide Richtungen, Feldverantwortung, Dry-Run, Konfliktbehandlung und Wiederanlauf. Profilbezogene Dokumentrevisionen für Paper Pro und Move berücksichtigen.

**Abnahme.** Zwei Gerätefassungen eines Buches behalten ihre vorgesehenen Zuordnungen. Umbenennung und Verschiebung führen zu keiner Dublette. Unveränderte Wiederholung erzeugt keine Mutation. Ein simulierter Abbruch nach Upload erzeugt beim Wiederanlauf keinen zweiten Upload. Gleichzeitige Änderungen und entfernte Objekte werden als Konflikte sichtbar. Bestehende Cloud-Tags und Ordner bleiben erhalten. Automatische Löschungen und riskante Ersetzungen annotierter Dokumente sind ausgeschlossen.

## 8. Anmerkungen und Lesefortschritt

**Lieferumfang.** Revisionsgebundene Erfassung und Wiederherstellung von Anmerkungen und Lesepositionen für die nachgewiesenen Adapterfähigkeiten. Archivierte sichtbare Annotationen und editierbare Stiftstriche getrennt ausweisen.

**Abnahme.** Live-Roundtrips für EPUB und PDF auf Paper Pro und Move protokollieren Geräte- und Softwareversionen, Cloud-ID, Dokumentrevision, Editierbarkeit und Lesestelle. Neustart, erneuter Abgleich, Offline-Konflikt und geänderte Paginierung sind geprüft. Die Ergebnis-Matrix benennt jede unterstützte Kombination und schützt die Originalrevision bei fehlendem Nachweis.

## 9. Kubernetes-Betrieb

**Lieferumfang.** Headless-Einstieg paketieren. Deklarative Bereitstellung für die gewählte Laufzeitform, persistenter Zustand, Secrets, kontrollierter Calibre-Zugriff sowie dokumentierte Sicherung und Wiederherstellung.

**Abnahme.** Ein reproduzierbarer Image-Build und ein Testdeployment führen einen Dry-Run und einen freigegebenen Lauf mit Testdaten aus. Unterbrechung und Neustart erhalten Auftragszustand und Zuordnungen. Ein Wiederherstellungstest stellt Zustand und benötigte Revisionen wieder bereit. Parallele Ausführungen verursachen keine konkurrierenden Bibliotheksschreibvorgänge. Fehler und Konflikte sind anhand von Logs oder Metriken erkennbar. Zugangsdaten erscheinen weder in Git noch in Artefakten oder Logs.

## Phasenübergreifende Freigabe

- Geändertes Verhalten mit Unit- und passenden Integrationstests abdecken. Externe Schnittstellen mit Vertragstests und gesonderten Live-Prüfungen bewerten.
- Exportregressionen, Auswirkungen auf Nutzerdaten und offene Verifikationslücken ausdrücklich festhalten.
- Wesentliche Entscheidungen als ADR dokumentieren und Architektur, Roadmap sowie Anwenderdokumentation an den tatsächlichen Stand anpassen.
