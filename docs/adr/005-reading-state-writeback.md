# ADR-005: Revisionsgebundener Rückweg für Lesestand und Textmarkierungen

- **Status:** Angenommen, Live-Freigabe ausstehend
- **Datum:** 2026-12-07

## Kontext

reMarkable speichert den letzten Leseseitenindex in der Dokumentmetadatei und Textmarkierungen entweder als `.highlights`-Datei oder in gezeichneten Seitenebenen. Ein Rückweg darf weder gezeichnete Striche ersetzen noch Cloud-Änderungen löschen oder eine andere Dokumentrevision treffen. Die verwendete rmapi-Bibliothek stellt Merge-fähige Schreibzugriffe für Lesestand und Textmarkierungen bereit.

## Entscheidung

Der Rückweg ist eine manuell startbare Calibre-Aktion für ausdrücklich ausgewählte Bücher und bleibt standardmäßig in den Smart-Export-Einstellungen gesperrt. Vor dem Schreiben wird ein Dry-Run mit Cloud-Ordner, Dokumentrevision, Format und SHA-256 des Buchinhalts erstellt; nach Bestätigung prüft der Adapter diese Werte unmittelbar vor jeder Änderung erneut. Der Seitenstand wird gesetzt. Textmarkierungen werden ausschließlich ergänzt, wenn Text, Start-/Längenanker und Gerätekoordinaten vorhanden sind. Bestehende Markierungen bleiben erhalten; Freihandstriche und ungeometrische Altdaten werden nicht zurückgeschrieben.

## Folgen

- Ein Dry-Run verändert weder die Cloud noch den Calibre-Bestand.
- Wiederholte Anwendungen ergänzen keine identischen Markierungen erneut.
- Eine gleichzeitig geänderte Revision, ein anderer Buchinhalt oder ein Ziel außerhalb des gewählten Ordners stoppt den Lauf.
- Das Aktivieren der Calibre-Einstellung ersetzt keine Live-Prüfung. Bis Paper Pro und Move mit EPUB und PDF geprüft wurden, bleibt die Funktion experimentell und auf einen isolierten Testordner beschränkt.
- Cloud-Schreibfehler können nach einer bestätigten Seitenstandsänderung auftreten; der Adapterbericht weist Teilresultate und Fehler aus.
