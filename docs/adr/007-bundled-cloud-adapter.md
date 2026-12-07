# ADR-007: Cloud-Adapter im Calibre-Plugin bündeln

- **Status:** Angenommen
- **Datum:** 2026-12-07

## Kontext

Der Cloud-Treiber wird als Python-Calibre-Plugin ausgeliefert, ruft für die
reMarkable-API aber ein Rust-Programm auf. Die bisherige Einrichtung verlangte,
Cargo separat auszuführen und den Pfad zur ausführbaren Datei in Calibre
auszuwählen. Das macht die Kontoanmeldung für normale Plugin-Nutzer unnötig
kompliziert und führt zu einer unvollständigen Installation.

## Entscheidung

Das Cloud-Plugin-ZIP enthält den Rust-Adapter für Betriebssystem und Architektur
des Release-Builds. Der Build ruft Cargo mit `--locked --release` auf und legt
das Programm im Plugin-Archiv ab. Calibre extrahiert es bei Bedarf in einen
privaten Unterordner seiner Konfiguration und startet es direkt. Die GUI zeigt
den mitgelieferten Adapterstatus; eine manuelle Dateiauswahl entfällt.

Cloud-Pakete sind plattformspezifisch. Der Releaseprozess muss für jede
unterstützte Plattform ein passendes Paket bereitstellen; ein Paket mit
falscher Architektur darf nicht als kompatibel ausgegeben werden. Ein bereits
konfigurierter externer Adapterpfad bleibt als Übergang für ältere Installationen
verfügbar, wird aber vom mitgelieferten Adapter überstimmt.

## Folgen

- Für Nutzer ist die Calibre-Plugin-Installation die einzige Adapterinstallation.
- Die einmalige reMarkable-Anmeldung und die Ordnerauswahl bleiben in Calibre.
- Release-Builds benötigen Rust/Cargo; die fertige Installation benötigt Cargo
  nicht.
- Plugin-Archive und CI-Artefakte müssen Betriebssystem und Architektur
  kenntlich machen und den eingebetteten Adapter prüfen.
- Das Gerätetoken bleibt in Calibres privater Konfiguration. Der Adapter ist
  ausführbarer Programmcode, kein Zugangsdatenbestandteil.
