# Bleepling

Bleepling ist eine lokal laufende Open-Source-Anwendung zur Anonymisierung von Audio- und Videodateien durch Bleeps für gesprochene Klarnamen und deckende Farbflächen für vertrauliche Angaben im Bild.

Ein Projekt führt durch sechs Schritte: **Aufnahme wählen**, **Ton wählen**, **Transkribieren**, **Namen prüfen**, **Schneiden** und **Ausgeben**. Jede Aufnahme hat ihren eigenen Bearbeitungsstand. Aus ihren Kapiteln entstehen einzelne Filme mit optionalen Titelkarten und Begleittexten.

Die Änderungen der Version **1.7.0** stehen in den [Versionshinweisen](RELEASE_NOTES_1.7.0.md).

## Hauptfunktionen

- zeitlich begrenzte, überlappende Bildschwärzungen mit wählbarem Vorlauf und gestaltbarem Stempel in Schritt 5
- lokale Verarbeitung von Audio- und Videodateien
- Erzeugung von WAV-Dateien aus Videos
- Transkription mit Whisper beziehungsweise faster-whisper
- Erzeugung und Prüfung zeitgestempelter Kandidaten-Dateien
- Arbeit mit Blocklist, Allowlist und Teilnehmerlisten
- kombinierter Prüf- und Entscheidungsworkflow im Reiter **„Namenslisten und Treffer prüfen“**
- Erzeugung von Times-Dateien mit Intervallen für gezielte Bleeps
- neuer Reiter **„Rohvideos zusammenfügen und Arbeitsclips erstellen“** zur Bildung eines Arbeitsvideos, zum manuellen Setzen von Schnittmarken und zur Erzeugung einzelner Clips als neue Projektmedien
- finaler Export gebleepter Video- oder Audiodateien über FFmpeg
- gezielte Nachbearbeitung bereits erzeugter Medien
- Vor- und Nachspannbilder mit synchron verlängerter Stille sowie Komma-Unterstützung bei Sekundeneingaben
- Erstellung von PNG-Titelkarten über den Reiter **„Titelkarten gestalten“**
- zweite Dachzeile / Untertitel sowie mehrzeilige Titelkarten-Layouts mit Live-Vorschau
- interaktive Titelkarten-Layoutfelder für Dachzeilen, Titelbox und Logos mit Verschieben, Skalieren und mittigem Einrasten
- projektweite Medienübersicht mit kategorisierten Dateibeständen und abschnittsbezogenem Öffnen der jeweiligen Ordner
- Einstellungs- und Log-Bereich für Prüfung, Installation, Render-Parameter und Fehlersuche

## Ziel des Projekts

Bleepling soll helfen, datenschutzrechtlich problematische Namensnennungen in Medien vor einer Veröffentlichung, Weitergabe oder Archivierung kontrolliert zu anonymisieren.

Die Anwendung ist nicht als allgemeine kreative Videoschnittsoftware gedacht, sondern als fachlich orientiertes Werkzeug für einen strukturierten Datenschutz-Workflow. Der Reiter **„Rohvideos zusammenfügen und Arbeitsclips erstellen“** ergänzt diesen Workflow um eine bewusst manuelle, kontrollierbare Vorbereitung größerer Ausgangsmedien. Der Reiter **„Titelkarten gestalten“** erweitert ihn zusätzlich um eine einfache, lokal arbeitende Möglichkeit zur Erstellung von Vor- und Nachspannkarten, ohne dafür separate Grafiksoftware zu benötigen.

## Wichtiger Hinweis

Bleepling kann sehr hilfreich sein, garantiert aber keine vollständige Erkennung aller personenbezogenen Namensnennungen.

Vor einer Veröffentlichung, Weitergabe oder sonstigen Nutzung anonymisierter Medien sollte deshalb immer eine zusätzliche menschliche Endkontrolle erfolgen.

## Open-Source-Status

Dieses Projekt wird als Open-Source-Software veröffentlicht.

Für die eigenen Softwarebeiträge gilt die [MIT-Lizenz](LICENSE). Der Copyright-Vermerk bezieht sich auf diese Beiträge. Für fremde Komponenten, Modelle und Inhalte gelten die Bedingungen ihrer jeweiligen Rechteinhaber. Einzelheiten stehen in den [Hinweisen zu Drittkomponenten](THIRD_PARTY_NOTICES.md).

## Voraussetzungen

Für den vollständigen Funktionsumfang werden insbesondere benötigt:

- Python 3.13 (getestet unter Windows)
- Tkinter
- FFmpeg
- Pillow
- faster-whisper
- ctranslate2
- openpyxl
- python-docx
- pdfplumber
- pypdf
- PyPDF2
- python-vlc

### Optionale Komponenten

Für GPU-beschleunigte Transkription oder bestimmte Hardware-Setups können zusätzlich NVIDIA-CUDA- und cuDNN-Komponenten erforderlich sein.

Für die eingebettete Vorschau im Reiter **„Rohvideos zusammenfügen und Arbeitsclips erstellen“** wird zusätzlich eine lokal installierte **VLC-/libVLC-Umgebung** benötigt. Bleepling liefert diese Umgebung nicht mit, sondern bindet sie – soweit vorhanden – lokal an.

Diese Komponenten sind **nicht Bestandteil dieses Projekts** und müssen bei Bedarf separat installiert werden.

## Reiter im Überblick

Die sechs nummerierten Reiter führen von der Aufnahme bis zur Ausgabe. Beim Start öffnet Bleepling das letzte Projekt am gespeicherten Arbeitsschritt. Unter **Aufnahme wählen** kannst Du die Quelle abspielen und vorhandene Kapitel direkt bearbeiten. Die **Projektübersicht** verwaltet die Aufnahmen. **Namen prüfen → Projektweit prüfen** durchsucht mehrere Aufnahmen. Unter **Aufträge** findest Du die Warteschlange und die fertigen Filme. Pro Aufnahme wählst Du Sprachspur und Ausgabeton. Gespeicherte Zeitversätze bleiben wirksam. Projekte speichern Entscheidungen und Positionen sofort. Unter **Weitere Werkzeuge** erreichst Du die Einzelfunktionen:

- **Projekt verwalten** – Projekt anlegen, laden und vollständige Projektordner nach Sicherheitsabfrage löschen
- **Mediendateien verwalten** – Projektmedien importieren und vorhandene Projektdateien strukturiert überblicken
- **Rohvideos zusammenfügen und Arbeitsclips erstellen** – Quellvideos sortieren, Arbeitsvideo bilden, manuell schneiden und Clips erzeugen
- **Namenslisten und Treffer prüfen** – Vorbereitung, Namenslisten, Kandidatenprüfung, Audio-Feinprüfung, Bleep-Parameter und Times-Ableitung
- **Video oder Audio mit eigenen Einstellungen ausgeben** – finaler Export gebleepter Video- oder Audiodateien
- **Fertigen Film nachbearbeiten** – zusätzliche Einzel-Bleeps sowie Vor- und Nachspannbilder
- **Titelkarten gestalten** – Erstellung, Vorschau und Export von PNG-Titelkarten
- **Gemerkte Schreibweisen …** – gespeicherte Textkorrekturen verwalten
- **Einstellungen und Protokolle** – technische Prüfung, Diagnose und Unterstützung bei Installationsschritten

Die früheren Reiter **„Bleeping“** und **„Treffer prüfen“** sind im sichtbaren Workflow weiterhin durch den kombinierten Reiter **„Namenslisten und Treffer prüfen“** ersetzt.

## Schnitt & Kapitel

Der Reiter **„Rohvideos zusammenfügen und Arbeitsclips erstellen“** ist für die kontrollierte Vorbereitung größerer Quellmedien gedacht. Er ergänzt den bisherigen Direktworkflow, ersetzt ihn aber nicht.

Unterstützt werden insbesondere:

- Auswahl und Sortierung mehrerer Quellvideos innerhalb eines Projekts
- Bildung eines projektbezogenen Arbeitsvideos
- Öffnen eines internen Schnittfensters mit eingebetteter Vorschau
- Setzen von Start- und Endmarken
- Anlegen, Aktualisieren und Löschen einzelner Clips
- Erzeugung ausgewählter oder aller Clips als neue Projektmedien im Projektordner

Wichtig ist dabei: Wer bereits mit fertig vorbereiteten Einzelvideos arbeiten möchte, kann weiterhin direkt im Reiter **„Namenslisten und Treffer prüfen“** einsteigen. Der neue Reiter ist ein zusätzlicher Vorbau und keine Pflichtstufe.

## Titelkarten

Der Reiter **„Titelkarten gestalten“** ist für die Erstellung statischer PNG-Karten im Format **1920 × 1080** gedacht. Diese Karten können insbesondere als Vor- oder Nachspannbilder im weiteren Workflow verwendet werden.

Unterstützt werden unter anderem:

- Dachzeile, zweite Dachzeile / Untertitel und Titeltext
- farbige Titelbox mit einstellbarer Größe
- vertikale Positionierung von Dachzeile, zweiter Dachzeile und Titelbox
- getrennte Farben, Schriftgrößen und Stilumschaltungen für die einzelnen Textebenen
- mehrzeilige Titel mit automatischer Einpassung in die verfügbare Titelbox
- Platzhalter für Dachzeilen nur in der Live-Vorschau, nicht im PNG-Export
- gezieltes Ausblenden von Dachzeile und zweiter Dachzeile
- Logos links unten und rechts unten
- interaktive Positionierung und Größenänderung von Dachzeile, zweiter Dachzeile, Titelbox sowie beiden Logo-Feldern direkt in der Live-Vorschau
- magnetisches Einrasten auf die Bildmitte mit sichtbaren Hilfslinien
- Sicherheitsabfrage beim projektbezogenen Export, wenn eine Titelkarte mit gleichem Dateinamen bereits vorhanden ist
- Hintergrundbild als Grundlayout mit automatischer Einpassung in das Zielformat
- Export direkt in den Projektordner `04_output/titlecards`
- zusätzlicher PNG-Export an einen frei wählbaren Ort

Die Live-Vorschau darf Hilfsrahmen, Platzhalter und Bearbeitungslinien anzeigen. Der eigentliche PNG-Export und die Verwendung als Vor- oder Nachspannbild werden dagegen ohne diese Hilfen erzeugt; ohne eigenes Hintergrundbild ist der Ausgabehintergrund weiß.

Im Zusammenspiel mit **„Fertigen Film nachbearbeiten“** ist wichtig: Vor- und Nachspannbilder werden dort synchron zum eigentlichen Medium zusammengesetzt. Die vorgeschalteten oder angehängten Bildsegmente verlängern intern auch die Audiospur mit stillen Abschnitten, sodass Bild- und Tonlauf des eigentlichen Videos erhalten bleiben.

Für Schriftarten werden **die lokal auf dem jeweiligen Windows-Rechner verfügbaren Systemschriftarten** genutzt. Bleepling liefert **keine eigenen Font-Dateien** mit. Die Prüfung der Nutzungsrechte verwendeter Schriftarten liegt daher beim jeweiligen Anwender.

## Einstellungen / Logs

Bleepling enthält einen eigenen Reiter **„Einstellungen und Protokolle“**. Dort kann die lokale Umgebung geprüft werden. Je nach Projektstand werden insbesondere kontrolliert:

- Python
- FFmpeg
- relevante Python-Module
- optionale CUDA-/cuDNN-Komponenten und Pfade
- python-vlc sowie optionale VLC-/libVLC-Komponenten
- Render-Backend und weitere technische Einstellungen

Seit Version **1.5.1** enthält dieser Reiter außerdem den Bereich **„Rendern / Ausgabe“**. Dort werden projektbezogen zentrale Renderwerte festgelegt:

- **Backend**: `auto` nutzt nach Möglichkeit GPU-Encoding und fällt sonst auf CPU zurück; `gpu` versucht bevorzugt den NVIDIA-Encoder; `cpu` nutzt bewusst den Prozessor.
- **Qualität (CQ/CRF)**: niedrigere Werte liefern höhere Qualität und größere Dateien; höhere Werte komprimieren stärker. Der Standard `30` entspricht dem bisherigen Verhalten der gezielten Nachbearbeitung.
- **Preset**: schnellere Presets rendern flotter, langsamere Presets können bei gleicher Qualität effizienter komprimieren.
- **Audio-Bitrate**: `96k` ist für Sprache meist ausreichend; höhere Werte sind sinnvoll, wenn Musik oder allgemeiner Ton wichtiger ist.
- **Skalierung**: **„Originalgröße beibehalten“** ist der sichere Standard für die gezielte Nachbearbeitung. `1280 px` erzeugt kleinere Web-Dateien, `1920 px` ist Full-HD-orientiert und kann kleine Quellen unnötig hochskalieren.

Die gezielte Nachbearbeitung übernimmt diese zentralen Renderwerte für Codec, Qualität, Preset, Audio-Bitrate und Skalierung. Die dortigen Fachparameter wie Bleep-Zeiten, Vorlauf, Nachlauf sowie Vor- und Nachspannbild bleiben weiterhin im Reiter **„Fertigen Film nachbearbeiten“**.

Der Bereich dient außerdem dazu, Installationshinweise, sichtbare Einrichtungsbefehle und Hilfetexte für typische Diagnosefälle bereitzustellen oder deren Ausführung lokal vorzubereiten.

Die sichtbare Prüfaktion läuft im aktuellen Stand über einen einzigen klaren Button **„Prüfung ausführen“**. Wenn eine Kontrolle nach Änderungen erneut nötig ist, wird dieselbe Prüfung einfach noch einmal über denselben Button gestartet.

Wichtig ist dabei: Externe Komponenten wie **FFmpeg**, **VLC/libVLC**, **CUDA** oder **cuDNN** werden durch Bleepling nicht mitgeliefert. Die Anwendung prüft nur deren Vorhandensein und unterstützt bei der Einrichtung.

### Leistungs-Selbsttest

Im geöffneten Projekt unter **Einstellungen / Logs → Leistungs-Selbsttest starten und Einstellungen übernehmen** misst Bleepling die lokale Transkription mit dem gewählten Whisper-Modell und den H.264-Export. Es verwendet eine beim ersten Leistungstest auf diesem PC erzeugte deutsche Sprachprobe und ein generiertes 20-Sekunden-Video. Ein fehlendes Sprachmodell wird beim ersten Lauf heruntergeladen. Die Messwerte erscheinen im Detailfeld. Die jeweils schnellste erfolgreich geprüfte Einstellung wird im Projekt gespeichert.

## Installation

### 1. Repository klonen oder herunterladen

Projekt lokal in einen beliebigen Ordner kopieren.

### 2. Python-Umgebung einrichten

Empfohlen wird eine virtuelle Umgebung.

Beispiel unter Windows:

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

### 3. FFmpeg separat installieren

Die Windows-Starter bevorzugen die Python-Umgebung im Projektordner `.venv`. FFmpeg und ffprobe können gemeinsam in `.venv\Scripts` liegen oder über den PATH erreichbar sein. Getestet mit FFmpeg 9.1, faster-whisper 1.2.1, CTranslate2 4.9.0 und PyAV 18.1.0.

FFmpeg ist **nicht Bestandteil** dieses Projekts.

### 4. VLC / libVLC bei Bedarf separat installieren

Für die eingebettete Vorschau im Reiter **„Rohvideos zusammenfügen und Arbeitsclips erstellen“** sollte eine lokal installierte VLC-/libVLC-Umgebung vorhanden sein.

Auch diese Komponente ist **nicht Bestandteil** dieses Projekts.

### 5. Optionale GPU-Komponenten installieren

Wenn GPU-Beschleunigung genutzt werden soll, müssen gegebenenfalls zusätzliche NVIDIA-CUDA- und cuDNN-Komponenten separat installiert werden.

Auch diese Komponenten sind **nicht Bestandteil** dieses Projekts.

### 6. Anwendung starten

Unter Windows stehen typischerweise folgende Startwege zur Verfügung:

#### Normaler Start ohne sichtbares Konsolenfenster

Doppelklick auf:

- `start_bleepling.vbs`

#### Stiller Start über Batch-Datei

Doppelklick auf:

- `start_bleepling_silent.bat`

#### Debug-Start mit sichtbarem Konsolenfenster

Doppelklick auf:

- `start_bleepling_debug.bat`

Dieser Startweg ist besonders hilfreich bei Fehlersuche und Entwicklungsarbeiten.

#### Alternativer Start über Python

```bash
set PYTHONPATH=src
python -m bleepling.app
```

## Typischer Arbeitsablauf

### Fortbildung mit mehreren Aufnahmen

1. Unter **Aufnahme wählen** den Stand pro Aufnahme prüfen, die Quelle kurz abspielen und in **Ton wählen** die gewünschte Spur anhören.
2. Unter **Transkribieren** ausgeschlossene Namen prüfen und bei Bedarf aus einer früheren Aufnahme vorschlagen lassen. Die Ausschlussliste gilt standardmäßig für das Projekt. Die laufende Transkription zeigt Prozentwert und Fortschrittsbalken.
3. Schreibweisen im Transkript korrigieren. In **Namen prüfen** die Fundstellen im Satzkontext anhören und entscheiden, welche hörbar bleiben.
4. Unter **Schneiden** Abschnitte abgrenzen und die gewünschten Abschnitte als Filme kennzeichnen.
5. In **Ausgeben** einen Film auswählen, gegebenenfalls umbenennen und ihm eine Titelkarte mit gemeinsamer Projektvorlage und eigener Anzeigedauer zuordnen. Anfang und Ende lassen sich direkt in der Filmvorschau kontrollieren.
6. Gewünschte Filme markieren und **Markierte Filme ausgeben** wählen. Das optionale TXT liegt neben dem Film im Ausgabeordner der Aufnahme. **Text exportieren …** erstellt unabhängig davon eine HTML-Lesefassung pro ausgewähltem Film. Für die nächste Aufnahme wieder in **Aufnahme wählen** einsteigen.

Der [Einstieg im Benutzerhandbuch](docs/Bleepling_Benutzerhandbuch.md#erste-aufnahme) beschreibt die Schritte mit Bildschirmabbildungen. Der Kurztest läuft mit der Projekt-Python-Laufzeit über `python tests/run_short_project.py`. Er verwendet vier kurze synthetische Aufnahmen, ein separates temporäres Projekt und ein Zeitlimit von 150 Sekunden. Der zusätzliche Whisper-Test verwendet ein lokal verfügbares tiny-Modell.

### Werkzeuge für vorbereitete Einzelvideos

1. Projekt anlegen oder laden
2. Video oder WAV-Datei importieren
3. im Reiter **„Namenslisten und Treffer prüfen“** eine WAV erzeugen, falls nur ein Video vorliegt
4. `words.json` aus WAV erzeugen
5. Kandidaten-Datei erzeugen
6. Blocklist, Allowlist und Teilnehmerlisten pflegen, falls sinnvoll; Teilnehmerlisten können dabei als Nachnamen, Vornamen oder in kombinierter Form übernommen werden
7. Kandidaten auswerten, Treffer im Audio prüfen und erforderlichenfalls feinjustieren
8. Bleep-Parameter im Reiter **„Namenslisten und Treffer prüfen“** festlegen und anwenden
9. Times-Datei mit Intervallen ableiten
10. bei Bedarf im Reiter **„Titelkarten gestalten“** eine Vor- oder Nachspannkarte erzeugen
11. gebleepte Audio- oder Videodatei über **„Video oder Audio mit eigenen Einstellungen ausgeben“** exportieren
12. Ergebnis manuell kontrollieren

### Erweiterter Workflow über „Schnitt & Kapitel“

1. Projekt anlegen oder laden
2. Quellvideos importieren
3. im Reiter **„Rohvideos zusammenfügen und Arbeitsclips erstellen“** Quellvideos sortieren
4. Arbeitsvideo aus der Auswahl bilden oder vorhandenes Arbeitsvideo wiederverwenden
5. im Schnittfenster Start- und Endmarken setzen
6. Clips anlegen und erzeugen
7. erzeugte Clips anschließend wie normale Projektmedien im Reiter **„Namenslisten und Treffer prüfen“** weiterverarbeiten
8. danach wie gewohnt Times-Datei ableiten und final exportieren

## Unterstützte Eingaben

### Medien

- MP4
- MOV
- MKV
- AVI
- M4V
- WMV
- WAV

### Teilnehmerlisten

- TXT
- CSV
- XLSX
- DOCX
- PDF

Im Reiter **„Namenslisten und Treffer prüfen“** können importierte Teilnehmerlisten wahlweise als **Nachnamen**, **Vornamen** oder in kombinierter Form in die Blocklist-Vorlage übernommen werden. Ein zusätzlicher Button **„Akt.“** baut die zuletzt importierte Teilnehmerliste mit den aktuell gesetzten Optionen erneut auf, ohne manuelle Blocklist-Einträge zu überschreiben.

### Titelkarten-bezogene Eingaben

- PNG
- JPG / JPEG
- BMP
- WEBP

## Projektstruktur

Zum Projekt gehören unter anderem folgende Verzeichnisse und Dateien:

- `01_input/video`
- `01_input/audio`
- `02_transcription/wav`
- `02_transcription/json`
- `03_processing/04_cutting/working_video`
- `04_output/videos`
- `04_output/audio`
- `04_output/titlecards`
- `99_config/app_state.json`
- `99_config/titlecards_state.json`
- `99_config/aufnahmen.sqlite3`

Fehlende neue Projektordner werden beim Laden bestehender Projekte nach Möglichkeit automatisch ergänzt, damit ältere Projekte weiterhin verwendet werden können.

## Projektstatus

Bleepling befindet sich in aktiver Weiterentwicklung.

Der aktuelle Stand kann funktionale, technische oder dokumentarische Unschärfen enthalten.

## Dokumentation

Die zentrale Benutzerdokumentation liegt als Markdown-Datei im Projekt vor:

- `docs/Bleepling_Benutzerhandbuch.md`
- `docs/INSTALLATION_WINDOWS_FUER_ABSOLUTE_ANFAENGER.md`

Zusätzlich ist das Handbuch direkt in die Anwendung integriert. Über den Button **„Hilfe“** kann es in der laufenden App angezeigt, durchsucht und vollständig oder kapitelweise als HTML, DOCX oder PDF exportiert werden.

Für Menschen ohne Entwicklerhintergrund gibt es zusätzlich eine besonders kleinschrittige Installationsanleitung:

- [Windows-Installationsanleitung für absolute Anfänger](docs/INSTALLATION_WINDOWS_FUER_ABSOLUTE_ANFAENGER.md)

PDF- oder DOCX-Fassungen gehören seit **1.5.3** nicht mehr zum offiziellen Release-Bestand.

## Mitwirken

Beiträge, Fehlermeldungen und Verbesserungsvorschläge sind willkommen.

Hinweise für Beiträge stehen in [CONTRIBUTING.md](CONTRIBUTING.md). Für vertrauliche Sicherheitsmeldungen gilt der [Meldeweg in SECURITY.md](SECURITY.md).

## Kontakt

Projektadresse: bleepling@email.de
