"""Offline help and Qt context help for the Calibre Smart Export plugin."""
from qt.core import QDialog, QDialogButtonBox, QTextBrowser, QVBoxLayout, QWhatsThis


HELP_HTML = r'''<!doctype html>
<html lang="de"><head><meta charset="utf-8"><style>
body { font-family: sans-serif; color: #263445; background: #f5f7fa; margin: 0; }
main { max-width: 820px; margin: 0 auto; padding: 28px 34px 36px; }
h1 { color: #172b4d; font-size: 25px; margin: 0 0 8px; }
.intro { color: #53657d; font-size: 14px; margin: 0 0 22px; }
h2 { color: #174a73; font-size: 17px; margin: 25px 0 8px; }
p, li { font-size: 13px; line-height: 1.55; }
.card { background: white; border: 1px solid #dce4ec; border-radius: 9px; padding: 13px 17px; }
.note { background: #eaf3fb; border-left: 4px solid #4789b8; padding: 10px 14px; margin: 14px 0; }
code { background: #edf1f5; padding: 1px 4px; border-radius: 3px; }
</style></head><body><main>
<h1>reMarkable Smart Export</h1>
<p class="intro">Bücher, Cloud-Inhalte und Lesedaten direkt in Calibre verwalten.</p>
<div class="card"><b>Schnellstart</b><ol>
<li>Verbinde den reMarkable-Cloud-Treiber und wähle den gewünschten Cloud-Ordner.</li>
<li>Markiere Bücher in Calibres Bibliothek und starte <b>reMarkable Smart Export</b>.</li>
<li>Smart Export bevorzugt EPUB. Falls nötig, kannst du EPUB-Erstellung oder ein vorhandenes PDF wählen.</li>
<li>Für Cloud-Abgleich und Lesedaten melde dich über <b>Bei reMarkable anmelden</b> an.</li>
</ol></div>
<h2>Bücher senden</h2>
<p>Smart Export sendet ausgewählte Bücher: vorhandene EPUB-Dateien haben Vorrang. Gibt es ein unterstütztes anderes Quellformat, kann Calibre daraus EPUB erzeugen. Bei PDF als Alternative kannst du das vorhandene PDF wählen. Originaldateien in Calibre bleiben erhalten.</p>
<p>Nur PDF oder EPUB wird direkt gesendet. Formate wie TPZ werden von Calibre nicht als Konvertierungsquelle unterstützt; die Fehlermeldung nennt das Format. Füge dafür eine EPUB- oder PDF-Datei hinzu.</p>
<h2>Cloud-Abgleich</h2>
<ul>
<li><b>Abgleich prüfen:</b> zeigt erkannte Bücher, Formate und offene Zuordnungen. Unsichere Treffer bleiben zur manuellen Prüfung.</li>
<li><b>Cloud-Bücher im Hintergrund abgleichen:</b> importiert neue Cloud-Dateien und ergänzt fehlende Formate, ohne vorhandene Dateien zu überschreiben.</li>
<li><b>Formate auf reMarkable aktualisieren:</b> aktualisiert die Calibre-Spalte mit aktiven EPUB- und PDF-Dateien im gewählten Ordner.</li>
<li><b>Calibre-Dubletten prüfen:</b> schlägt eindeutige Treffer vor; Löschen oder Zusammenführen wird erst nach Auswahl und Bestätigung ausgeführt.</li>
</ul>
<h2>Tags und Lesedaten</h2>
<ul>
<li><b>Tags jetzt abgleichen</b> und <b>Abgleich prüfen</b> gleichen unterstützte Tags zwischen Calibre und Cloud ab. Entfernungen und Konflikte werden nicht stillschweigend übernommen.</li>
<li><b>Lesestand und Anmerkungen abrufen</b> übernimmt verfügbare Daten aus der Cloud in Calibre.</li>
<li><b>Lesestand und Anmerkungen senden</b> zeigt vor dem Zurückschreiben eine Vorschau. Textmarkierungen werden ergänzend übertragen; bestehende Cloud-Markierungen werden nicht gelöscht.</li>
<li><b>Komplettabgleich</b> startet die verfügbaren Buch-, Tag- und Lesedaten-Abgleiche nacheinander.</li>
</ul>
<div class="note"><b>Wichtig:</b> Calibre ist die führende Bibliothek. Der Versand nach reMarkable erfolgt nur für ausdrücklich ausgewählte Bücher. Automatische Hintergrundoptionen findest du in den Smart-Export-Einstellungen.</div>
<h2>Kurzhilfe an einem Steuerelement</h2>
<p>Drücke <b>Umschalt+F1</b> und klicke auf eine Option oder Schaltfläche. Falls Calibre das Tastenkürzel abfängt, nutze den Menüpunkt <b>Kontexthilfe</b> und klicke danach auf das Element. Kurze Hinweise erscheinen außerdem beim Verweilen über einem Element.</p>
</main></body></html>'''


def open_help(parent):
    dialog = QDialog(parent)
    dialog.setWindowTitle('Hilfe zu reMarkable Smart Export')
    dialog.resize(780, 720)
    browser = QTextBrowser(dialog)
    browser.setHtml(HELP_HTML)
    browser.setOpenExternalLinks(False)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=dialog)
    buttons.rejected.connect(dialog.reject)
    buttons.accepted.connect(dialog.accept)
    layout = QVBoxLayout(dialog)
    layout.addWidget(browser)
    layout.addWidget(buttons)
    dialog.exec()


def enter_context_help():
    QWhatsThis.enterWhatsThisMode()
