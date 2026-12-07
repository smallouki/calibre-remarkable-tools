# ADR-006: reMarkable-Anmeldung in Calibre verwalten

- **Status:** Angenommen
- **Datum:** 2026-12-07

## Kontext

Der Cloud-Treiber setzt bisher ein außerhalb Calibres vorhandenes `~/.rmapi`
Token voraus. Neue Nutzer können sich damit nicht vollständig aus der Calibre-
Oberfläche verbinden. Das reMarkable-Kontopasswort darf nicht vom Plugin
erfasst oder gespeichert werden. Die Geräteanmeldung erfolgt über einen
einmaligen Code von der reMarkable-Geräteverbindungsseite; der Austausch
liefert ein langlebiges Gerätetoken.

## Entscheidung

Calibre öffnet die reMarkable-Geräteverbindungsseite und nimmt den einmaligen
Code entgegen. Der Rust-Adapter liest ihn über stdin, tauscht ihn gegen ein
Gerätetoken und schreibt dieses ohne Ausgabe des Tokeninhalts in eine neue
Datei im Calibre-Konfigurationsordner. Die Datei erhält Berechtigungen `0600`.
Der Adapter erhält den Pfad über `REMARKABLE_DEVICE_TOKEN_FILE`; das Token
erscheint weder in Prozessargumenten noch in Plugin-JSON oder Logs.

Ein bereits gespeichertes Calibre-Token wird bei einer ausdrücklich
bestätigten Neuanmeldung zunächst als private Backup-Datei erhalten. Calibre
setzt den Token-Dateipfad bei jedem Adapteraufruf explizit und verwendet nie
`~/.rmapi`. Nur eigenständige CLI-Aufrufe ohne Calibre-Tokenpfad dürfen diese
Datei weiterhin verwenden.

## Folgen

- Neue Nutzer können Kontoanmeldung, Ordnerauswahl und Verbindung innerhalb
  der Calibre-Einstellungen abschließen.
- Die Verbindung benötigt weiterhin einen Browser für den offiziellen
  reMarkable-Code; Calibre übernimmt nicht die Passworteingabe.
- Die Token-Datei ist an das lokale Calibre-Benutzerkonto gebunden und muss
  bei einer Calibre-Migration geschützt mit übertragen werden.
- Calibre-Verbindung und standalone CLI bleiben getrennt; die CLI kann
  weiterhin `~/.rmapi` verwenden.

## Referenzen

- [rmapi-rs Anmeldung und DeviceToken::register](https://docs.rs/crate/rmapi-rs/latest)
- [reMarkable Geräteverbindung](https://my.remarkable.com/device/desktop/connect)
