# Third-Party Notices

Dieses Projekt **Bleepling** verwendet oder unterstützt die Nutzung verschiedener Drittanbieter-Komponenten und Open-Source-Bibliotheken.

Diese Übersicht dient der Transparenz. Sie ersetzt nicht die jeweils maßgeblichen Lizenztexte der einzelnen Projekte.

## Grundsatz

Der Copyright-Vermerk in der **MIT-Lizenz** bezieht sich auf die eigenen Softwarebeiträge zu Bleepling. Die Rechte an Fremdcode, Modellgewichten, Wörterbüchern und Medien Dritter liegen bei den jeweiligen Rechteinhabern. Das Öffnen oder Bearbeiten einer Aufnahme in Bleepling ändert die Rechte an dieser Aufnahme und ihren Inhalten nicht.

Einige für den Betrieb oder Teilfunktionen erforderliche Komponenten stammen von Drittanbietern und unterliegen deren jeweiligen Lizenzen.

Dabei ist besonders zu unterscheiden zwischen:

- **Python-Bibliotheken**, die typischerweise über `pip` installiert werden
- **externen Systemkomponenten**, die von Bleepling genutzt oder geprüft, aber **nicht mit dem Projekt ausgeliefert** werden

## Vogelgrafiken

Die Idee und die Gestaltungsvorgaben für die Bleepling-Vögel stammen vom Projektinitiator. Die grafische Umsetzung erfolgte mit generativer KI von OpenAI. Die Programmsymbole beruhen auf diesen Motiven.

## Sprachprobe des Leistungstests

Beim ersten Leistungstest erzeugt die auf dem PC installierte deutsche Windows-Sprachsynthese eine kurze Probe aus zwei Beispielsätzen. Bleepling speichert sie im lokalen Benutzerverzeichnis und verwendet sie bei weiteren Tests erneut.

## Python-Bibliotheken

Nach aktuellem Projektstand werden insbesondere folgende Python-Pakete verwendet oder unterstützt:

### Pillow
- Zweck: Bildverarbeitung und grafische Funktionen
- Projekt: Pillow
- Lizenz der lokal geprüften Paketfassung laut Paketmetadaten: MIT-CMU. Für andere Fassungen gilt der jeweils mitgelieferte Lizenztext.

### PyAV, spaCy und deutsches Sprachmodell

PyAV wird für das Lesen von Mediendaten verwendet. Das Python-Paket nennt BSD-3-Clause, die eingebundenen Multimedia-Bibliotheken haben eigene Lizenzbedingungen. spaCy und das deutsche Modell de_core_news_sm dienen der lokalen Namenserkennung. Beide installierten Pakete nennen MIT. Die Installation bezieht diese Pakete separat. Die Herkunfts- und Lizenzhinweise in den jeweiligen Paketen gelten weiterhin.

### faster-whisper
- Zweck: Transkription
- Projekt: faster-whisper
- Lizenz: MIT

### ctranslate2
- Zweck: Laufzeitumgebung für Transkriptionsfunktionen
- Projekt: CTranslate2
- Lizenz: MIT

### openpyxl
- Zweck: Import von XLSX-Dateien
- Projekt: openpyxl
- Lizenz: MIT

### python-docx
- Zweck: Import von DOCX-Dateien
- Projekt: python-docx
- Lizenz: MIT

### pdfplumber
- Zweck: strukturierter PDF-Import
- Projekt: pdfplumber
- Lizenz: MIT

### pypdf
- Zweck: PDF-Verarbeitung
- Projekt: pypdf
- Lizenz: BSD-3-Clause

### PyPDF2
- Zweck: zusätzliche beziehungsweise ältere PDF-Kompatibilität
- Projekt: PyPDF2
- Lizenz: BSD-3-Clause

### python-vlc
- Zweck: Python-Bindings für libVLC zur eingebetteten Vorschau und Wiedergabe
- Projekt: python-vlc
- Lizenz: LGPL-2.1-or-later
- Hinweis: **Das Paket bindet an eine bereits separat installierte VLC-/libVLC-Umgebung an.**

## Externe Systemkomponenten

### VLC / libVLC
- Zweck: optionale eingebettete Vorschau- und Wiedergabe-Engine insbesondere im Reiter **„Schnitt & Kapitel“**
- Lizenz: libVLC und weite Teile der libVLC-Module stehen nach VideoLAN unter LGPL 2.1 oder später
- Hinweis: **VLC wird nach der vorgesehenen Veröffentlichungsform nicht mit Bleepling ausgeliefert, sondern getrennt installiert und als externe Systemkomponente genutzt.**

### FFmpeg
- Zweck: Audio-/Video-Verarbeitung, Rendern, Export sowie Bildung von Arbeitsvideos und Clips
- Lizenz: je nach Build und Konfiguration, typischerweise LGPL 2.1+ oder GPL
- Hinweis: **FFmpeg ist nicht Bestandteil dieses Projekts und wird nicht mit Bleepling ausgeliefert.**

Bleepling kann FFmpeg prüfen, seine Verfügbarkeit melden und bei der Einrichtung unterstützen. Die Installation von FFmpeg erfolgt jedoch getrennt vom Projekt und in Verantwortung der Nutzerin oder des Nutzers.

### NVIDIA CUDA / cuDNN
- Zweck: optionale GPU-Beschleunigung für bestimmte Transkriptions- oder Laufzeitumgebungen
- Lizenz: proprietäre Lizenzen der jeweiligen Hersteller beziehungsweise Anbieter
- Hinweis: **CUDA- und cuDNN-Komponenten sind nicht Bestandteil dieses Projekts und werden nicht mit Bleepling ausgeliefert.**

Bleepling kann das Vorhandensein bestimmter CUDA- oder cuDNN-Dateien und -Pfade prüfen. Daraus folgt jedoch nicht, dass diese Komponenten Teil der Open-Source-Distribution von Bleepling sind.

## Modelle und transkriptionsbezogene Komponenten

Je nach Konfiguration können zusätzlich Modellgewichte oder weitere transkriptionsbezogene Ressourcen verwendet werden. Für deren Nutzung, Lizenzbedingungen und zulässige Weitergabe sind die jeweils einschlägigen Vorgaben der betreffenden Projekte maßgeblich.

Diese Ressourcen sind gesondert zu betrachten und nicht automatisch Teil dieses Repositorys.

## Keine Mitlieferung bestimmter Drittkomponenten

Zur Klarstellung:

Folgende Komponenten werden von Bleepling nach der derzeit vorgesehenen Veröffentlichungsform **nicht mitgeliefert**, sondern müssen bei Bedarf separat installiert werden:

- VLC / libVLC
- FFmpeg
- NVIDIA CUDA
- NVIDIA cuDNN
- sonstige systemnahe GPU- oder Laufzeitkomponenten

Bleepling bietet insoweit nur Unterstützung bei Prüfung, Diagnose und Einrichtung.

## Ergänzende Namensprüfung

Optional spricht Bleepling die lokale HTTP-Schnittstelle von Ollama an. Ollama und die vom Anwender installierten Modellgewichte werden separat bezogen und unterliegen ihren jeweiligen Lizenzbedingungen. Bleepling lädt für diese Funktion keine Modelle herunter. [Projekt Ollama](https://github.com/ollama/ollama)

## Rechtschreibprüfung

Spylls liest lokale Hunspell-Wörterbücher. Die englischen Wörterbuchdaten sind im Python-Paket enthalten. Das deutsche Wörterbuch wird aus einer vorhandenen LibreOffice- oder Hunspell-Installation geladen. [Spylls und Lizenzhinweise](https://github.com/zverok/spylls)

## Geltungsbereich dieser Hinweise

Diese Übersicht beschreibt die Komponenten, die Bleepling in dieser Version verwendet oder optional einbindet. Für die Pflege dieser Angaben ist das Bleepling-Projekt verantwortlich. Welche Nutzungsrechte für eine einzelne Drittkomponente gelten, ergibt sich aus dem Lizenztext ihrer jeweiligen Version.
