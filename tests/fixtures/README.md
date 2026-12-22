# Test-Fixtures

- `libreoffice-realworld.pdf` – mit LibreOffice 26.8 aus
  `libreoffice-source.html` als PDF exportiert. Enthält echten Text.
- `scan-photo.pdf` – die erste Seite von `libreoffice-realworld.pdf` wurde mit
  `pdftoppm` gerastert, als leicht gedrehtes Graustufen-JPEG gespeichert und in
  eine neue PDF-Seite eingebettet. Die Seite hat bewusst keine Textebene.
- `word-document.docx` – mit LibreOffice aus demselben HTML erzeugt. Wird im
  Test als `.pdf` hochgeladen, um eine umbenannte Office-Datei zu prüfen.
- `html-page.pdf` – eine minimal nachgebaute, statische Moodle-Anmeldeseite.
  Der Inhalt ist HTML; die Datei trägt nur die Endung `.pdf`, genau wie die
  Dateien, die versehentlich als Webseite gespeichert wurden.

Die Fixtures enthalten keine Zugangsdaten oder persönlichen Daten.
