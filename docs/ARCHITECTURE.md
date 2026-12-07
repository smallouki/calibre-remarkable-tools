# Architektur von remarkable-tools

## Bestand und Geltungsbereich

Die Zielarchitektur ist geplant. Der Ausgangsstand auf Commit `4175ea9` umfasst drei Calibre-Plugins in Version 0.1.0 mit deklarierter Mindestversion Calibre 9.18.0.

- [Paper Pro](../drivers/paper-pro/__init__.py) und [Paper Pro Move](../drivers/paper-pro-move/__init__.py) sind virtuelle Ordnertreiber auf Basis von `USBMS`. Sie exportieren EPUB/PDF in lokale Verzeichnisse. Die Profile unterscheiden sich in Produkt-ID und Bildschirmdaten. Ein gerätespezifisches PDF-Layout ist bislang offen.
- [Smart Export](../smart-export/action.py) orchestriert Auswahl, Calibre-Konvertierung und Transfer in der GUI. Die [reine Formatwahl](../remarkable_tools/core/export.py) ist unmittelbar wiederverwendbar. Das Konvertierungsprofil `tablet` gilt für beide Geräte. Der Cloud-Import erfolgt manuell.
- [Build](../build.py) erzeugt vier Plugin-ZIPs und ein gemeinsames Installationsbundle mit deterministischen Archiveinträgen. Das Cloud-ZIP enthält den nativen Rust-Adapter für Betriebssystem und Architektur des Build-Rechners. [Tests](../tests/) prüfen Formatwahl, Paketinhalt und Treibermetadaten. Die [GitLab-Konfiguration](../.gitlab-ci.yml) enthält Test-, Artefakt- und Secret-Detection-Jobs. Eine Distributionslizenz ist [offen](../LICENSE-NOTICE.md).

## Zielbild und Modulgrenzen

GUI, CLI und ein optionaler Headless-Worker rufen dieselben Anwendungsfälle auf. Ein modularer Python-Monolith bündelt diese Anwendungsfälle und ihre Adapter. Metadata Manager und Cloud Sync sind eigenständige Komponenten innerhalb dieses Monolithen. Beide können separat konfiguriert und ausgeführt werden.

- **Fachkern.** Bibliotheks-, Buch- und Dokumentreferenzen, Formatwahl, Revisionen, Vorschläge und Änderungspläne. Regeln sind unabhängig von Qt, Calibre-GUI, externen Diensten und Betriebsumgebung testbar.
- **Metadata Manager.** Bibliotheksinventar, Quellenabgleich, Inhaltsanalyse, Taxonomie, Schlagwörter und Duplikatkandidaten. Bibliografische Recherche funktioniert bei deaktivierter KI.
- **Cloud Sync.** Dokumentzuordnung, Abgleichplanung, Konflikte, Wiederanlauf und Adapterfähigkeiten. Eine konfigurierte Synchronisation setzt keine Metadatenanreicherung voraus.
- **Export.** Weiterhin zwei installierbare Ordnertreiber und der bisherige Smart-Export-Einstieg. Versionierte Ausgabeprofile adressieren bei Bedarf Paper Pro und Move separat. Die bestehende Formatwahl bleibt eine gemeinsame Regel. Calibre-spezifische Konvertierung und Transfer bleiben Integrationsaufgaben.
- **Adapter.** Calibre-Bibliothekszugriff, Format- und Textgewinnung, bibliografische Quellen, KI-Anbieter, Cloud-Transport und eigener Zustand. Die Anwendungsfälle definieren deren Verträge. Integrationscode hängt vom Kern ab. Ein Einstieg bindet die passenden Adapter für seine Umgebung.

Die vorhandenen Plugin-Verzeichnisse, Importmarker und drei ZIP-Artefakte bilden die Kompatibilitätsgrenze. Der Smart-Export-Build bettet die GUI-unabhängige Formatwahl als `core/export.py` ein. Die Inventar-CLI und ihre Adapter werden separat aus dem Arbeitsbaum gestartet.

## Umgesetzte Entscheidungen für Phasen 0 und 1

### ADR-001 · Gemeinsamer Kern in der vorhandenen Paketierung

**Status** Akzeptiert. Der gemeinsame Kern liegt in `remarkable_tools/core/`. Der Build übernimmt die für Smart Export benötigten Module in dessen Calibre-Plugin-Namespace. Ein extern installiertes Python-Paket zur Plugin-Laufzeit würde einen zusätzlichen Installationsschritt erfordern. Die Einbettung hält die drei ZIPs separat installierbar und grenzt Inventar und Calibre-GUI voneinander ab. Der ZIP-Build verwendet unkomprimierte Einträge, feste Rechte und feste Zeitstempel.

### ADR-002 · Lokales Inventar auf temporärer Metadatenkopie

**Status** Akzeptiert für lesende Inventare. Calibre erhält über `calibre-debug` ausschließlich den Pfad einer temporären Kopie von `metadata.db`. Die dokumentierte `new_api` liefert Felder und registrierte Formate. Direkter CLI-Zugriff auf die Originalbibliothek kann beim Öffnen Datenbankpflege auslösen. Calibres Pfadauflösung für Formate kann Dateien umbenennen. Die Anwendung liest deshalb Größen und optionale Hashes getrennt anhand des von Calibre gelieferten Buchordners und der registrierten Dateiendung. Mehrdeutige Zuordnungen sind Fehler. Bei erkanntem Journal oder Änderungen während des Kopierens wird die Bibliothek ausgelassen. Ein Scan über mehrere Bibliotheken ist keine gemeinsame Momentaufnahme. Calibre-Benutzereinstellungen werden nur zur lokalen Pfaderkennung gelesen.

Die persistente Calibre-Bibliotheks-ID und die numerische Buch-ID bilden den Buchschlüssel. Die Calibre-Buch-UUID wird zusätzlich exportiert. Bei doppelter Bibliotheks-ID bleibt der lexikografisch erste aufgelöste Pfad im Katalog. Weitere Pfade erscheinen als Konflikt. Kopien übernehmen die Bibliotheks-ID. Ein isoliert betrachteter Klon lässt sich deshalb ohne zusätzliche Registrierung nicht von einer verschobenen Bibliothek unterscheiden. Wenn Calibre beim Öffnen die Metadatenkopie verändert, prüft das Inventar die ID auf einer zweiten Kopie. Nur reproduzierbare IDs fließen in den Katalog ein. Für spätere Schreiboperationen ist die Identitäts- und Zugriffspolitik erneut zu entscheiden.

Der Leser schreibt Metadatensätze als temporäres JSONL. Der Aufrufer verarbeitet Bücher einzeln und schreibt den Katalog fortlaufend. Der Speicher des Aufrufers wächst hauptsächlich mit der Anzahl unterschiedlicher Tags und Bibliotheken. Calibres eigener Cache benötigt Speicher für jeweils eine Bibliothek. Der Bericht ist ein Snapshot ohne persistente Inventardatenbank. Spätere inkrementelle Verarbeitung ist separat zu entscheiden.

## Metadata Manager

### Inventar, Recherche und Vorschläge

Ein Inventar ordnet jede lokale Buch-ID einer stabilen Bibliothekskennung zu. Es erfasst verfügbare Formate, relevante Felder und die für den Abgleich benötigten Revisionen. Pfadwechsel und Bibliothekskopien brauchen eine explizite Identitätsregel.

Bibliografische Adapter liefern normalisierte Kandidaten mit Quellenkennung, Abrufzeit und belegten Feldern. Identifikatoren wie ISBN sind mit Sprache, Auflage und Verlag abzugleichen. Fehlende, mehrdeutige und widersprüchliche Angaben bleiben als solche sichtbar. Jeder Vorschlag enthält Zielbuch, Feld, Ausgangswert, Zielwert, Quelle und Begründung. Manuelle Werte und Tags bleiben erhalten. Bei einem Konflikt ist eine ausdrückliche Entscheidung pro Änderung nötig.

### Inhaltsanalyse und Taxonomie

Formatadapter extrahieren Text und Herkunftspositionen aus EPUB, PDF, MOBI und AZW3. Scans werden als OCR-Bedarf erkannt. Eine spätere OCR-Integration kann denselben Textvertrag bedienen und Seitenreferenzen mitführen. Extraktion und Klassifikation berücksichtigen Deutsch, Englisch, Französisch und Arabisch, einschließlich Unicode, arabischer Schriftrichtung bei der Darstellung und sprachübergreifender Zuordnungen.

Ein KI-Adapter liefert strukturierte Themen- und Schlagwortvorschläge für Ollama, OpenAI oder OpenAI-kompatible APIs. Die Anwendung validiert die Ausgabe gegen Taxonomie und Schema. Sie speichert zur Nachvollziehbarkeit Inhaltsrevision, Modellkennung, Taxonomieversion und die für die Entscheidung nötigen Belege. Buchtext ist Eingabedatenmaterial. Modellantworten führen zu Vorschlägen, die denselben Freigabe- und Anwendungsablauf wie bibliografische Änderungen nutzen. Externe Übertragung verlangt eine ausdrückliche Freigabe für Zielanbieter und Umfang. Die Auswahl von Ollama allein sagt nichts über den Standort des Endpunkts aus.

Die bibliotheksübergreifende Taxonomie definiert stabile Knoten-IDs, Elternbeziehungen, lokalisierte Benennungen und Synonyme. Versionen machen Verschiebungen, Umbenennungen und stillgelegte Knoten nachvollziehbar. Hierarchische Kategorien und zusätzliche freie Schlagwörter bleiben getrennt modelliert. Die Calibre-Projektion pro Bibliothek kennzeichnet verwaltete Zuordnungen und schützt manuell gepflegte Tags.

### Ollama-Pilot

Der Vorschlagslauf `python3 -B -m remarkable_tools.classification` liest einen explizit vorbereiteten JSON-Testbestand. Er überträgt Titel, Autoren, Sprachen, Serie und je nach Variante eine gekürzte Beschreibung an den vom Nutzer freigegebenen Ollama-Endpunkt. Bibliotheksschlüssel, bestehende Tags und Dateipfade bleiben auf der Client-Seite. Der Client verlangt eine strukturierte Antwort mit bis zu drei erlaubten Themen, gestattet Enthaltung und legt Vorschläge und Fehler als lokale JSONL-Datei ab. Ein solcher Lauf schreibt weder in Calibre noch in die reMarkable Cloud.

Für den ersten Pilot dient `qwen3:8b` als Basismodell. Die Stichprobe vergleicht bei vorhandener Beschreibung zusätzlich die Zuordnung ohne Beschreibung. Unterschiedliche Ergebnisse zeigen die Auswirkung des Zusatztexts. Die fachliche Trefferqualität erfordert eine menschlich bewertete Referenz. Typ-, Geräte-Tags und ausgewählte Schreibvarianten wurden nur für diese Pilotliste ausgeblendet. Diese Auswahl ist noch keine freigegebene Taxonomie.

Der Klassifikator kann mit `--include-genres` zusätzlich die [breiten Genre-Kategorien](../remarkable_tools/genre_tags.json) verwenden. Kriminalroman und Thriller teilen einen Begriff, Biografie umfasst auch Autobiografie und Memoiren. Historischer Roman und Humor & Satire ergänzen das Vokabular auf derselben Ebene. Liebesroman und Abenteuerroman ergänzen die Liste, wenn Beziehung beziehungsweise Abenteuer die Haupthandlung tragen. Mehrbändige Zyklen werden über die Calibre-Serie gruppiert. Länge und generationenübergreifende Handlung allein rechtfertigen kein Genre-Tag. Historischer Roman setzt eine reale historische Epoche voraus. Dystopie erfordert eine beklemmende Gesellschaftsordnung als zentrales Motiv. Utopie bleibt ein Kandidat für Werke, deren Schwerpunkt ein idealer Gesellschaftsentwurf ist. Die Aufnahme basiert auf wiederkehrenden Hinweisen in Calibre-Metadaten. Für reMarkable wird ein Genre durch eine konkrete Dokumentzuordnung sichtbar. Dafür ist pro Cloud-Dokument ein eigener Beleg erforderlich.

Ein Bestandslauf verwendet `remarkable_tools.bulk_classification`. Er fasst nur identische Modelleingaben zusammen und erhält die Buchzuordnung pro Bibliothek. Der Bericht ist an den Hash des Eingabekatalogs und das Modell gebunden. Ein Neustart verarbeitet nur Eingaben ohne gültiges Ergebnis. Bestehende Calibre-Tags aus dem erlaubten Vokabular dienen als Kontext. Schreibpläne bilden pro Buch die Vereinigung von bisherigen Tags und vorgeschlagenen Ergänzungen, sichern den Vorzustand und prüfen die Aktualität vor der Anwendung. Die Cloud bleibt bei diesem Lauf unverändert.

### Duplikaterkennung

Ein Formathash liefert Evidenz für identische Dateien. Ausgabenkennungen und bibliografische Merkmale liefern Kandidaten für dieselbe Ausgabe. Normalisierte Titel, Urheber und Werkbeziehungen liefern Hinweise auf dasselbe Werk. Übersetzungen, andere Ausgaben und verschiedene Formate können zusammengehören und bleiben eigenständige Einträge. Ergebnisse enthalten Ebene, Evidenz und begründete Unsicherheit. Kandidaten werden zur Prüfung vorgelegt. Es gibt keine automatischen Löschungen oder Zusammenführungen.

## reMarkable Cloud Sync

### ADR-004 · Calibre als führende Bibliothek

**Status** Akzeptiert, Umsetzung offen. Calibre bleibt Eigentümer der Bibliotheksmetadaten und der Auswahl ausgehender Bücher. Ein Cloud-Abgleich importiert aktive EPUB- und PDF-Dokumente im ausgewählten Ordner nach Calibre, wenn sie dort noch nicht vertreten sind. Aus Calibre werden ausschließlich ausdrücklich ausgewählte Bücher übertragen.

**Kontext.** Der Cloud-Treiber zeigt 160 aktive Bücher, während der aktuelle Hash-Abgleich nur 46 eindeutige Dateiidentitäten mit Alexandria verbindet. Die Gerätespalte „Auf dem Gerät“ verwendet Calibres eigene Metadatenzuordnung und berücksichtigt diese Hash-Links nicht. Deshalb zeigt sie nur 19 Bücher. Eine teilweise Tag-Synchronisation würde den eigentlichen Buchbestand nicht angleichen.

**Entscheidung.** Cloud-ID und Calibre-Buch-UUID bilden die dauerhafte Buchverknüpfung. Format-Hashes und Revisionen dienen zur Erstzuordnung und zur Erkennung geänderter Inhalte. Eindeutige Hash-Treffer werden automatisch verknüpft. Für übrige Cloud-Dokumente verwendet der Import Calibres Duplikaterkennung anhand der eingebetteten Buchmetadaten. Neue Bücher werden in die Calibre-Bibliothek aufgenommen; bereits vorhandene, eindeutig erkannte Bücher werden ohne Ersetzen lokaler Formate verknüpft. Ein Calibre-Buch kann je Format mit höchstens einem Cloud-Dokument verknüpft sein. So können getrennte EPUB- und PDF-Dokumente demselben Calibre-Buch zugeordnet werden, während doppelte Cloud-Dokumente desselben Formats als konkrete Problemfälle angezeigt und für den Lauf ausgelassen werden. Andere eindeutige Import- und Linkaktionen laufen weiter. Beim Tag-Abgleich werden lokale Ergänzungen pro Calibre-Buch vereinigt und Cloud-Baselines je Dokument geführt. Der Tag-Abgleich kann auf verifizierten Links laufen; unverknüpfte oder veraltete Bücher werden dabei ausgelassen. Nach Buchimport aktualisiert derselbe Dialog Inventar und Vorschau und verwendet gültige temporäre Quelldateien erneut.

**Ausgehender Pfad.** Der Benutzer wählt Bücher in Calibre aus und startet den Cloud-Export. EPUB hat Vorrang; falls kein EPUB und keine unterstützte konvertierbare Quelle existiert, wird PDF unverändert übertragen. Nicht ausgewählte Bücher und sonstige Calibre-Formate werden nicht automatisch gesendet. Cloud-Ordner und Dokumente werden niemals automatisch gelöscht.

**Folgen.** Der initiale Abgleich benötigt eine vollständige Cloud-Datei- und Metadatenprüfung. Hash-Treffer werden ohne Inhaltsänderung übernommen. Calibres Duplikaterkennung kann nicht jede inhaltlich gleiche, aber bibliografisch abweichende Ausgabe automatisch entscheiden; solche Fälle bleiben sichtbar, statt Dubletten oder Überschreibungen zu riskieren. Native Gerätemarkierungen müssen dieselbe persistente Zuordnung verwenden oder durch eine eindeutige Cloud-Verknüpfung ergänzt werden.

### Identität und Änderungsabgleich

Eine persistente Zuordnung verbindet Cloud-Konto und Cloud-ID mit Bibliothekskennung, Calibre-Buch-ID, Ausgabeprofil und exportierter Dokumentrevision. Eine Buchreferenz kann mehrere Fassungen für Paper Pro und Move haben. Der Dateiname ist Anzeigeinformation. Die Revision bindet den tatsächlich übertragenen Inhalt an das verwendete Profil. Umbenennungen und Bewegungen ändern diese Identität nicht.

Der bidirektionale Abgleich vergleicht den lokalen Stand und den Cloud-Stand mit dem zuletzt bestätigten Stand. Die Feldverantwortung bestimmt übertragbare Änderungen. Bestehende Cloud-Tags und Ordnerhierarchien bleiben erhalten. Projektverwaltete Felder benötigen klar abgegrenzte Zuständigkeiten. Parallele Änderungen am selben Feld, entfernte Dokumente und uneindeutige Zuordnungen werden als Konflikte ausgewiesen. Entfernte Objekte lösen keine automatischen Löschungen auf der Gegenseite aus.

Vor einer externen Mutation wird der Ausführungszustand dauerhaft gespeichert. Operationen erhalten eine stabile Kennung. Nach einem Timeout oder Abbruch prüft der nächste Lauf den tatsächlichen Cloud-Stand. Ein unklarer Upload wird erst nach eindeutiger Zuordnung wiederholt. Der bestätigte Abgleichstand wird nach erfolgreicher Prüfung fortgeschrieben. Ein unveränderter zweiter Lauf erzeugt keine weiteren Mutationen.

### Adapter und Gerätezustand

Vorhandene Cloud-Werkzeuge werden auf Wartung, Lizenz, Kontoanmeldung, Revisionserkennung, Wiederanlauf und Unterstützung der benötigten Lese- und Schreiboperationen geprüft. Der Adapter legt die nachgewiesenen Fähigkeiten offen. Die bisherigen Plugin-Exporte funktionieren unabhängig davon. Die Bestandsanalyse hat für den gewünschten Cloud-Roundtrip keinen unterstützten API-Vertrag des Herstellers nachgewiesen.

Der Erhalt sichtbarer Anmerkungen in einem PDF und der Erhalt editierbarer Stiftstriche sind unterschiedliche Fähigkeiten. Editierbare Striche, Seitenanker und native Lesepositionen gehören zur konkreten Dokumentrevision. Eine neu konvertierte PDF- oder EPUB-Fassung kann andere Seiten oder Anker haben. Bestehende annotierte Revisionen bleiben erhalten, bis ein getesteter Migrationspfad vorliegt. Für betroffene Kombinationen werden Erfassung, Wiederherstellung und erneuter Abgleich auf Paper Pro und Move mit EPUB und PDF separat geprüft. Unterstützte Lesepositionen müssen nach einem Roundtrip an dieselbe Stelle führen.

## ADR-003 · Erstklassifikation und bidirektionaler Themenabgleich

**Status** Vorgeschlagen. Der Nutzer hat die direkte Token-Verbindung, die bidirektionale Calibre-Anbindung und die Erstklassifikation des Bestands vor dem schreibenden Abgleich vorgegeben. Feldprojektion, Zuordnung und Konfliktregeln sind zu verifizieren.

**Kontext.** Der vorhandene Rust-Tagger nutzt `rmapi-rs` mit einem lokalen Device-Token. Sein Audit benutzt beim Start den allgemeinen Synchronisationspfad. Für einen reinen Inventarlauf ist ein separater Lesevertrag erforderlich. Calibre enthält historisch gewachsene Tags. reMarkable enthält die Ausgangsbegriffe für ein kontrolliertes Themenvokabular.

**Stand des Leseadapters.** [Cloud-Inventar](../remarkable-tagger/README.md#cloud-inventory) verwendet den bestehenden lokalen Device-Token und `Client::list_items_with_content()` direkt. Das Inventar startet keine Bibliothekssynchronisation. Es liefert die Zuordnung von Cloud-ID, Elementrevision und Elternordner sowie getrennte Tag-Statistiken. Für Ollama ist die Häufigkeit auf aktiven EPUB- und PDF-Dokumenten der Ausgangspunkt. Die Calibre-Einstellungen speichern den ausgewählten Cloud-Ordner per UUID. Der Inventaradapter übernimmt diese Einstellung oder eine explizite UUID und begrenzt das Ergebnis auf den aktiven Teilbaum. Bei fehlender oder ungültiger Auswahl wird kein kontoweiter Abgleich gestartet. Ein kontoweites Inventar für die Ordnerauswahl ist nur explizit vorgesehen. Der spätere schreibende Adapter muss denselben Teilbaum vor jeder Mutation prüfen. Die endgültige Integration des Rust-Adapters in den Python-Einstieg bleibt offen.

**Vorgeschlagener Ablauf.**

1. Cloud-Dokumente, Ordnerbezüge und Dokument-Tags direkt mit dem Device-Token lesend inventarisieren. Token-Quelle lokal halten. Papierkorb sowie Seiten- und Ordnertags getrennt behandeln. Den bestehenden Rust-Code hinter einer schmalen Schnittstelle prüfen. Der Python-Fachkern bleibt Eigentümer der Klassifikations- und Abgleichregeln.
2. Bestehende reMarkable-Themen als versioniertes Ausgangsvokabular kuratieren. Ollama klassifiziert über einen freigegebenen LAN-Endpunkt und liefert erlaubte Themen-IDs mit Belegen oder eine leere Auswahl. Vokabularerweiterungen werden separat freigegeben. Der erste Lauf ist eine Vorschau für eine repräsentative Stichprobe, danach folgt die Erstklassifikation aller ausgewählten Bibliotheken.
3. Das Ergebnis in Calibre über eine dedizierte, mehrwertige Spalte wie `#themen` sichtbar machen. Historische Tags bleiben verfügbar. Falls sie später konsolidiert werden sollen, braucht das einen separaten Änderungsplan mit Sicherung und Rollback.
4. Existierende Cloud-Dokumente mit Calibre-Buchreferenzen und gegebenenfalls Ausgabeprofilen persistent verbinden. Eindeutige Belege können Zuordnungen bestätigen. Titelähnlichkeit liefert Kandidaten zur Prüfung. Ein Cloud-Dokument mit mehreren plausiblen Calibre-Ausgaben braucht eine explizite Zuordnung.
5. Die erste gemeinsame Themenbasis pro Zuordnung als Dry-Run planen. Bestehende Cloud-Themen, die der Klassifikator ausgelassen hat, werden zur Prüfung vorgelegt. Nach der Freigabe den auf beiden Seiten verifizierten Stand speichern. Danach je Tag mit der letzten bestätigten Basis vergleichen. Einseitige additionsfähige Änderungen übertragen, Änderungen auf beiden Seiten anhand der Themen-ID zusammenführen, soweit sie unabhängig sind. Entfernte Themen zunächst als Vorschlag behandeln. Freigabepflichtige Konflikte umfassen konkurrierende Identitäts- oder Zuordnungsänderungen und Fälle mit nicht eindeutigem Ausgangsstand. Fremde Cloud-Tags und Ordner bleiben erhalten.

**Optionen und Folgen.** Ein Abgleich des gesamten Standardfelds `Tags` würde historische Calibre-Tags und fremde Cloud-Tags in denselben Änderungsbereich ziehen. Eine eigene Themenprojektion begrenzt den Abgleich auf das freigegebene Vokabular und verlangt dafür eine definierte Calibre-Spalte pro Bibliothek. Ein unabhängiger Cloud-Adapter ermöglicht lesenden Pilot und Vertragstests vor dem Schreibzugriff. Die Optionen Rust-Adapter und direkte Python-Anbindung bleiben bis zum Protokoll- und Fähigkeitsnachweis offen. Die cloudseitige Kennzeichnung projektverwalteter Zuordnungen muss vor automatischer Entfernung belastbar sein.

## Anwendung, Wiederherstellung und Betrieb

Massenaktionen erzeugen zunächst einen Dry-Run mit Zielobjekten, Feldänderungen, Konflikten und vorgesehenen externen Zugriffen. Die Vorschau verändert weder Bibliotheks- noch Cloud-Daten oder bestätigte Abgleichstände. Regeln zur Übertragung von Buchinhalten gelten auch im Dry-Run. Die Anwendung prüft Ausgangswerte und Revisionen erneut und nutzt dokumentierte Calibre-Schnittstellen für Schreiboperationen. Direkte Schreibzugriffe auf `metadata.db` sind ausgeschlossen.

Vor Metadatenänderungen werden Ausgangswerte gesichert. Das Änderungsprotokoll hält Auftrags-ID, betroffene Bücher, Quelle, Freigabe, Vorher-/Nachher-Werte und Ergebnis fest. Rücknahme läuft über denselben Calibre-Adapter und prüft, ob der angewandte Wert noch aktuell ist. Spätere Benutzeränderungen werden als Konflikte ausgewiesen. Teilerfolge bleiben pro Änderung erkennbar. Zugangsdaten gehören in einen geeigneten lokalen oder betrieblichen Secret Store. Logs und Testdaten enthalten keine Tokens oder unnötigen Buchtext.

Die ersten Betriebsformen sind Desktop und CLI. Kubernetes kann später denselben Headless-Einstieg ausführen. Eine Instanz mit persistentem Zustand und kontrolliertem Schreibzugriff pro Bibliothek ist die Ausgangsoption. Ein CronJob passt zu periodischen Läufen, ein Deployment zu dauerhaftem Betrieb. Bei Neustart müssen Auftragszustand und Zuordnungen erhalten bleiben. Backups umfassen den eigenen Zustand und die für Wiederherstellung benötigten Revisionen. Die Zielkonfiguration umfasst reproduzierbare Images, deklarative Manifeste, kontrollierten Netzwerkzugriff sowie Metriken für Fehler, Konflikte und offene Aufträge.

## Entscheidungsregister

Vom Projektauftrag festgelegt sind modularer Monolith, GUI-unabhängiger Kern, getrennte Komponenten, austauschbare Adapter und Erhalt der Exportpfade. Die folgenden Entscheidungen sind offen. Bei Abschluss wird ein ADR mit Status, Kontext, Optionen, Begründung, Folgen und gegebenenfalls Ablösepfad erfasst.

| Thema | Optionen und Entscheidungskriterium | Spätestens vor |
| --- | --- | --- |
| Bibliotheksidentität und schreibender Calibre-Zugriff | GUI-API, CLI und Content Server auf Kopien, konkurrierende Schreiber und Änderungsprüfungen untersuchen. Das lesende Inventar folgt ADR-002. | Phase 4 |
| Persistenz und Sicherung | Projekt-eigene SQLite-Datei für einen Worker oder Server-Datenbank bei nachgewiesenem Mehrschreiberbedarf. Migration, Sperren, Backup und Wiederherstellung prüfen. | Phase 4 |
| Bibliografische Quellen | Calibres Metadatenplugins und direkte Quellenadapter nach Abdeckung, Ausgabequalität, Kontingenten und Nutzungsbedingungen vergleichen. | Phase 2 |
| Taxonomie und Projektion | Versionierte Datei oder persistierter Katalog. Calibre-Custom-Column und Tag-Projektion anhand von Migrationen und Erhalt manueller Werte vergleichen. | Phase 3 |
| Extraktion und KI | Formatbibliotheken und Calibre-Konvertierung vergleichen. Modell- und Anbieterwahl anhand mehrsprachiger Qualität, Datenschutz und Betriebskosten treffen. OCR separat bewerten. | Phase 3 |
| Duplikatregeln | Für die Calibre-Ansicht gilt [ADR-004](adr/004-calibre-duplicate-actions.md): heuristische Kandidaten, explizite Nutzerauswahl, Calibre-Papierkorb und keine Überschreibung kollidierender Zielformate. Evidenz und Abdeckung sind anhand eines beschrifteten Korpus weiter zu messen. | Phase 5 |
| Cloud-Adapter | [ADR-007](adr/007-bundled-cloud-adapter.md): Rust-Adapter als plattformspezifische Datei im Cloud-Plugin bündeln und bei Bedarf in Calibres Konfiguration extrahieren. | Phase 6 |
| Feldverantwortung und Ausgabeprofile | Zuordnung, Konfliktregeln, Revisionswechsel und gerätespezifische Fassungen vor Cloud-Schreibzugriff entscheiden. | Phase 7 |
| Native Anmerkungen und Leseposition | Verfügbare Anker, editierbare Wiederherstellung und Grenzen bei Revisionstausch auf beiden Geräten prüfen. | Phase 8 |
| Kubernetes-Topologie und Distribution | CronJob oder Deployment, kontrollierter Bibliothekszugriff, Secret Store, Speichermodell und Lizenz für veröffentlichte Artefakte klären. Die Distributionslizenz ist bereits vor der ersten öffentlichen Veröffentlichung relevant. | Phase 9 |

Die [Roadmap](ROADMAP.md) verknüpft die Entscheidungen mit Test- und Freigabekriterien.
