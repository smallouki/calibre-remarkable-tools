# ADR-004: Calibre-Dublettenaktionen über die Calibre-API

- **Status:** Angenommen
- **Datum:** 2026-12-07

## Kontext

Die Calibre-GUI soll Dublettenkandidaten anzeigen und gezielte Aktionen erlauben. Die Erkennung kann Titel-/Autorenähnlichkeit oder identische Formatbytes belegen, aber nicht zuverlässig entscheiden, ob verschiedene Ausgaben, Übersetzungen oder Neuauflagen dasselbe Werk sind. Ein Merge kann außerdem Formate mit gleichem Formatnamen vorfinden.

## Entscheidung

Die Smart-Export-Erweiterung scannt die Bibliothek in einem sichtbaren, abbrechbaren Calibre-Auftrag und zeigt anschließend Kandidatengruppen samt Evidenz und einer Aktionsauswahl pro Zeile. Wenn normalisierter Titel und Autor übereinstimmen, alle Format-SHA-256-Hashes lesbar sind, mindestens ein Format bytegleich geteilt wird und kein gleichnamiges Format unterschiedliche Bytes enthält, wird die Zusammenführung in den kleinsten Calibre-Buchdatensatz vorausgewählt. Nur in einzelnen Büchern vorhandene Zusatzformate werden dabei ergänzt. Es wird erst nach explizitem Klick auf „Bereinigen“ und Bestätigung geschrieben. Alle übrigen Fälle haben standardmäßig keine Aktion. Merge-Ziele und Papierkorb-Aktionen werden pro Buch explizit gewählt. Calibre-APIs übertragen fehlende Formate, Metadaten und Zusatzdateien. Ein Formatkonflikt überschreibt das Zielformat nicht. Gelöschte oder zusammengeführte Quellbücher werden über Calibre in den wiederherstellbaren Papierkorb verschoben.

## Folgen

- Die Kandidatenliste bleibt eine Prüfhilfe; nur streng bytegleiche Gruppen erhalten vorausgewählte Merge-Aktionen, die der Nutzer bestätigt.
- Automatische Vorauswahl erfordert übereinstimmende normalisierte Titel-/Autorenmetadaten, vollständige Hashes und mindestens ein bytegleiches gemeinsames Format ohne Konflikt in weiteren Formaten; die Anwendung erfordert weiterhin Nutzerbestätigung.
- Formatkonflikte müssen separat durch den Nutzer gelöst werden.
- Aktionen nutzen Calibres Bibliotheks-API und schreiben nicht direkt in `metadata.db`.
- Die bestätigte Bereinigung läuft als nicht abbrechbarer Calibre-Auftrag, um Teilschritte nicht durch einen Abbruch auseinanderzureißen. Vor dem ersten Schreibzugriff wird der Scanstand für alle betroffenen Bücher geprüft.
- ThreadedJob-Abschlussfunktionen, die Qt oder die Calibre-GUI verwenden, müssen über `calibre.gui2.Dispatcher` auf den GUI-Thread geleitet werden.
- Ein Fehler nach einem Teilschritt kann bereits ergänzte Zielformate oder Metadaten hinterlassen; die Quellbücher bleiben bis zum abschließenden Papierkorb-Schritt erhalten. GUI- und Teilausfalltests sind vor Abschluss erforderlich.
- Gleichlautende Titel/Autoren können Neuauflagen oder Übersetzungen sein und erfordern manuelle Prüfung.
