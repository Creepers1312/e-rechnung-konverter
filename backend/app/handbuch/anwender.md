# Anwenderhandbuch

Der **E-Rechnung Konverter** macht aus Ihren Rechnungen gültige E-Rechnungen nach EN 16931:

- **ZUGFeRD / Factur-X**: ein PDF, in das die Rechnungsdaten als XML eingebettet sind. Der Empfänger kann es lesen wie bisher, seine Software liest die Daten automatisch.
- **XRechnung**: eine reine XML-Datei. Öffentliche Auftraggeber (Behörden, Stadtwerke …) verlangen dieses Format.
- **EHF**: eine reine XML-Datei im europäischen **Peppol**-Format (Peppol BIS Billing 3.0). In Norwegen ist es das übliche E-Rechnungsformat; viele Firmen in anderen Ländern empfangen es ebenfalls über das Peppol-Netz.

Viele Rechnungen erledigt die App **automatisch**. Sie werden nur gebraucht, wenn etwas fehlt oder unklar ist.

> **Kurz gesagt:** Auf der Startseite sehen Sie, ob etwas „Zu prüfen“ ist. Öffnen, fehlende Angaben ergänzen, „Erzeugen“ klicken – fertig.

## Anmelden

Öffnen Sie die Adresse der App im Browser und melden Sie sich mit Ihrem Benutzernamen und Passwort an. Die Zugangsdaten bekommen Sie von Ihrem Administrator.

![Anmeldung](img/anmeldung.png)

- Bei der **ersten Anmeldung** müssen Sie ein eigenes Passwort festlegen (mindestens 10 Zeichen).
- Nach längerer Inaktivität werden Sie aus Sicherheitsgründen automatisch abgemeldet.
- Nach 5 falschen Versuchen ist die Anmeldung für 5 Minuten gesperrt.

## Die Startseite

![Startseite](img/startseite.png)

Oben sehen Sie, was ansteht:

| Kachel | Bedeutung |
|---|---|
| **Zu prüfen** | Rechnungen, bei denen die Automatik Hilfe braucht. Ein Klick öffnet die Liste. Rot = es wartet etwas. |
| **Heute erzeugt** | Wie viele E-Rechnungen heute erstellt wurden. Ein Klick öffnet das Archiv. |
| **Automatik** | „läuft“ = SAP- und PDF-Eingang werden überwacht. „gestört“ = bitte den Administrator informieren. |

Darunter liegt die **Ablagefläche**: Ziehen Sie eine oder mehrere Rechnungen (PDF oder SAP-IDoc) hinein oder klicken Sie darauf.

### Kennzahlen und Diagramme

![Kennzahlen](img/startseite-kennzahlen.png)

- **E-Rechnungen im laufenden Monat** und **Rechnungsvolumen** (brutto, in Euro) – mit Vergleich zum Vormonat bis zum selben Tag.
- **Automatisierungsquote**: Anteil der Rechnungen der letzten 30 Tage, die ohne einen Klick entstanden sind.
- **Ø Zeit bis zur Freigabe**: wie lange Rechnungen im Schnitt in „Zu prüfen“ lagen.
- **E-Rechnungen pro Tag** (automatisch / von Hand), **Volumen pro Monat**, **Formate und Quellen** und die **Top-Käufer**.

Fahren Sie mit der Maus über eine Säule, um die genauen Werte zu sehen. Über **„Tabelle“** rechts oben in jedem Diagramm sehen Sie die Zahlen als Liste.

## Eine Rechnung umwandeln

1. Klicken Sie links auf **Umwandeln** (oder ziehen Sie die Datei auf die Startseite).
2. Legen Sie die PDF-Rechnung oder das SAP-IDoc (`.xml`) ab.

![Umwandeln – Datei ablegen](img/umwandeln-start.png)

Die App liest die Rechnung und zeigt links das **Original** und rechts die **erkannten Daten**:

![Erkannte Daten prüfen](img/umwandeln-pruefen.png)

3. Wählen Sie oben das Format: **ZUGFeRD** (Standard), **XRechnung** (für Behörden) oder **EHF** (Peppol, z. B. für Kunden in Norwegen).
4. Prüfen Sie die Felder. Felder mit einem roten **\*** sind Pflicht – für das gewählte Format und nach deutschem Steuerrecht (§ 14 UStG: dazu gehören auch das **Liefer-/Leistungsdatum** und die **Straße** von Käufer und Verkäufer). Wurde am Tag der Rechnung geliefert, übernimmt **„= Rechnungsdatum“** das Datum mit einem Klick. Die Markierung passt sich an: XRechnung verlangt mehr als ZUGFeRD (z. B. Leitweg-ID und E-Rechnungs-Adressen), und bei Reverse Charge oder innergemeinschaftlicher Lieferung wird zusätzlich die USt-IdNr. des Käufers zur Pflicht. Oben steht laufend, ob die Rechnung vollständig ist:
   - **✓ Bereit** – alles in Ordnung.
   - **„n Fehler“** – im roten Kasten steht, was fehlt. **„→ zum Feld“** springt direkt zur Stelle.
   - Meldungen mit **„Offizielle Prüfung …“** stammen aus den amtlichen Regeln für E-Rechnungen (EN 16931, bei XRechnung zusätzlich die deutschen XRechnung-Regeln, bei EHF die Peppol-Regeln). Diese Prüfung läuft, sobald alle Pflichtfelder ausgefüllt sind. Eine Rechnung, die sie nicht besteht, würde der Empfänger ablehnen, deshalb lässt sie sich erst nach der Korrektur erzeugen. Wenn Sie die Meldung nicht zuordnen können, wenden Sie sich mit der Regelnummer (z. B. `BR-CO-26`) an Ihren Administrator.
5. Klicken Sie auf **„ZUGFeRD erzeugen“**, **„XRechnung erzeugen“** bzw. **„EHF erzeugen“**. Die Datei wird heruntergeladen und im Archiv gespeichert.

**Gut zu wissen**

- **ZUGFeRD dauert ein paar Sekunden:** Die Datei wird beim Erzeugen in das Archivformat **PDF/A-3** umgewandelt und geprüft. Meldungen mit **„PDF/A-…“** betreffen die PDF-Datei selbst, nicht Ihre Eingaben. Meist hilft es, es später noch einmal zu versuchen. Lässt sich das Original-PDF nicht umwandeln, erzeugen Sie die Rechnung als **XRechnung**.

- **Gescannte PDFs** werden automatisch per Texterkennung gelesen – Seite für Seite, auch wenn der Scanner einen Stempel oder eine eigene (schlechte) Textebene eingefügt hat. Prüfen Sie hier Zahlen und Namen besonders genau.
- **Text falsch oder gar nicht gelesen?** Oben auf **„Texterkennung erzwingen“** klicken: Das PDF wird komplett neu per Texterkennung gelesen (Änderungen im Formular gehen dabei verloren).
- **Summen** rechnet die App immer selbst nach: Jede Position zeigt ihren Betrag in der Spalte **„Gesamt netto“**, darunter stehen **Summe netto**, die Steuer je Satz (bzw. z. B. „Ausfuhr (steuerfrei)“) und der **Gesamtbetrag brutto**. „✓ wie PDF“ heißt: stimmt mit der Rechnung überein; „≠ PDF …“ zeigt den abweichenden Betrag aus dem PDF – dann bitte die Positionen prüfen.
- **Käuferdaten** wie E-Rechnungs-Adresse oder Leitweg-ID werden aus dem Kundenstamm (SAP) bzw. aus früheren Rechnungen ergänzt. Unter „Käufer“ können Sie über **„Aus Adressbuch übernehmen“** auch selbst suchen.
- **Preis je 100 kg / 1000 kg:** Steht der Preis pro 100 oder 1000 Einheiten auf der Rechnung, trägt die App das in der Spalte **„je“** der Positionen ein und rechnet den Positionsbetrag entsprechend.
- **Steuerfreie Lieferungen:** Steht „tax free export“, „steuerfreie Ausfuhr“ oder „innergemeinschaftliche Lieferung“ auf der Rechnung und ist keine Umsatzsteuer ausgewiesen, werden die Positionen automatisch steuerfrei gesetzt.
- **Land:** Ins Feld „Land“ klicken – es öffnet sich eine Liste mit Kürzel und Land (häufige Länder oben). Tippen Sie das Kürzel oder den Namen, z. B. „CR“ oder „Costa“, und wählen Sie mit Klick oder Enter.
- **Auslandsanschriften** ohne deutsche „PLZ Ort“-Zeile werden über die Länderzeile am Ende erkannt (z. B. „… SAN JOSÉ“ / „COSTA RICA“). Für Käufer im Ausland genügt der Ort; die PLZ ist nur bei deutschen Anschriften und für XRechnung Pflicht.
- Mit **„PDF ausblenden“** bekommt das Formular mehr Platz.
- Wechseln Sie ruhig zwischendurch die Seite – die angefangene Rechnung bleibt erhalten.
- **Firma:** Arbeiten Sie für mehrere eigene Firmen, erkennt die App am Briefkopf (USt-IdNr., IBAN, Name), welche Firma die Rechnung ausgestellt hat. Oben in der Leiste steht die erkannte **Firma**; stimmt sie nicht, wählen Sie die richtige aus.

### Felder im PDF zuordnen (statt abtippen)

Hat die Erkennung ein Feld falsch oder gar nicht gelesen, zeigen Sie der App einfach, wo der Wert steht:

1. Über der PDF-Vorschau auf **„Felder zuordnen“** klicken. Die Wörter im PDF werden leicht blau hinterlegt.
2. Den Wert im PDF **anklicken** – z. B. die Rechnungsnummer. Mehrere Wörter (etwa eine Firmenanschrift) wählen Sie aus, indem Sie mit gedrückter Maustaste einen **Rahmen ziehen**.
3. Rechts das passende **Feld im Formular anklicken**. Der Wert wird eingetragen.

![Felder im PDF zuordnen](img/felder-zuordnen.png)

Die Zuordnung wird **für diese Firma gespeichert**: Bei den nächsten Rechnungen derselben Firma liest die App das Feld automatisch an dieser Stelle – auch wenn der Wert länger ist oder der Block etwas verrutscht (die Beschriftung daneben, z. B. „Beleg-Nr.:“, dient als Bezugspunkt). Gespeichert wird für die Kopfdaten (Nummer, Daten, Referenzen, Käuferanschrift, Fälligkeit …); Positionen werden nur übernommen, nicht dauerhaft verknüpft. Mit **„Zuordnen beenden“** schalten Sie den Modus wieder aus. Gespeicherte Zuordnungen sind grün umrandet.

### Mehrere Rechnungen auf einmal (Stapel)

Legen Sie mehrere Dateien gleichzeitig ab. Fehlerfreie Rechnungen werden sofort umgewandelt; nur die mit Fehlern müssen Sie öffnen und korrigieren. Alle Ergebnisse lassen sich am Ende als ZIP-Datei herunterladen.

## Zu prüfen

Rechnungen aus dem automatischen Eingang (SAP und Scanner/Netzlaufwerk), bei denen etwas fehlt, landen in **Zu prüfen**. Die Zahl im Menü zeigt, wie viele warten.

![Liste „Zu prüfen“](img/zu-pruefen-liste.png)

- Die Spalte **„Was fehlt“** nennt den Grund, z. B. fehlende Käuferanschrift.
- **„Prüfung starten“** öffnet die älteste Rechnung. Nach dem Erzeugen öffnet sich automatisch die nächste.
- Ein Klick auf eine Zeile öffnet genau diese Rechnung.

![Rechnung aus „Zu prüfen“ bearbeiten](img/zu-pruefen-bearbeiten.png)

Ergänzen Sie die rot markierten Felder und klicken Sie auf **„Erzeugen“**. Ist eine Rechnung doppelt oder ungültig, können Sie sie **verwerfen** – sie verschwindet dann aus der Liste (im Protokoll bleibt das nachvollziehbar).

## Archiv

Jede erzeugte E-Rechnung wird im Archiv gespeichert – egal ob von Hand oder automatisch.

![Archiv](img/archiv.png)

- **Suche** nach Rechnungsnummer, Käufer oder eigener Firma, Filter nach **Zeitraum**, **Firma**, **Format** und **Quelle**. Die Spalte **„Firma“** zeigt, welche eigene Firma die Rechnung ausgestellt hat.
- **Herunterladen** lädt die E-Rechnung erneut herunter.
- Mehrere Einträge per Häkchen auswählen und gemeinsam als **ZIP** herunterladen.
- In der Spalte **„Von“** steht, wer die Rechnung erzeugt hat („worker“ = automatisch).

## Hilfe

Dieses Handbuch finden Sie jederzeit links unter **Hilfe**. Über das Inhaltsverzeichnis springen Sie zu einem Thema; **„Drucken / als PDF“** erstellt eine Druckfassung.

![Hilfe](img/hilfe.png)

## Passwort ändern und abmelden

Unten links finden Sie **„Passwort ändern“** und **„Abmelden“**.

![Passwort ändern](img/passwort.png)

Haben Sie Ihr Passwort vergessen, kann ein Administrator es zurücksetzen. Sie vergeben dann bei der nächsten Anmeldung ein neues.

## Häufige Fragen

**Die Rechnung zeigt „Name des Käufers fehlt“, obwohl er auf dem PDF steht.**
Bei ungewöhnlichen Briefbögen oder schlechten Scans findet die Erkennung den Käufer nicht immer. Tragen Sie ihn ein oder übernehmen Sie ihn aus dem Adressbuch. Fällt das bei einem Layout häufig auf, kann der Administrator eine Vorlage dafür anlegen.

**Eine gespeicherte Feldzuordnung ist falsch.**
Ordnen Sie das Feld einfach neu zu – die alte Zuordnung wird ersetzt. Ein Administrator kann Zuordnungen unter **Verwaltung → Firmen** auch löschen.

**Wann ZUGFeRD, wann XRechnung, wann EHF?**
Für Unternehmen genügt in der Regel ZUGFeRD. Öffentliche Auftraggeber verlangen meist XRechnung und eine **Leitweg-ID**. Kunden, die über das **Peppol-Netz** empfangen – vor allem in Norwegen –, verlangen EHF.

**Was bedeutet „E-Rechnungs-Adresse“?**
Die Adresse, an die der Käufer E-Rechnungen empfangen möchte. Für XRechnung ist sie Pflicht, meist eine E-Mail-Adresse. Für **EHF** braucht es stattdessen eine **Peppol-ID** in der Form `Schema:Kennung`, zum Beispiel `0192:987654321` (norwegische Organisationsnummer) oder `9930:DE123456789` (deutsche USt-IdNr.). Fehlt sie, bildet die App sie aus der USt-IdNr., wenn das möglich ist: Norwegen `NO…MVA` → `0192:…`, Deutschland `DE…` → `9930:DE…`. Die Peppol-ID Ihres Kunden steht im Peppol-Verzeichnis oder Sie erfragen sie beim Kunden.

**Was braucht EHF zusätzlich?**
Eine **Käuferreferenz oder Bestellnummer**; eine der beiden genügt. Sitzen Käufer und Verkäufer beide in Deutschland, ist die Käuferreferenz Pflicht. Die erzeugte Datei schicken Sie über Ihren Peppol-Zugangspunkt (Access Point). Die App erzeugt und prüft die Datei, sie verschickt sie nicht.

**Ich habe aus Versehen eine falsche Rechnung erzeugt.**
Erzeugen Sie die korrigierte Rechnung neu. Für eine bereits verschickte Rechnung gilt das übliche Vorgehen (Storno/Gutschrift) – bitte mit der Buchhaltung abstimmen.

**Die Kachel „Automatik“ zeigt „gestört“.**
Bitte den Administrator informieren. Rechnungen gehen dabei nicht verloren; sie werden verarbeitet, sobald die Automatik wieder läuft.
