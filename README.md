**English:** DutyRoster is an open-source staff scheduling and working-time application for guest houses, clubs, and retreat centres. Self-host it with Docker Compose or run it locally with `uv`.

# DutyRoster

DutyRoster hilft Vereinen, Gästehäusern und Freizeithäusern bei Dienstplanung, Abwesenheiten, Arbeitszeiten und Gruppenaufenthalten. Diese neutrale Version enthält ausschließlich Beispieldaten und ist zur eigenen Installation gedacht.

**Kostenlos & Open Source (MIT) – lass gerne einen ⭐ Star da!**

![Automatischer Monatsdienstplan in DutyRoster](docs/screenshots/01-dienstplan.png)

## Funktionen

- Automatische Dienstplanung mit OR-Tools und Unterstützung für Monatsübergänge
- Berücksichtigung des Jugendarbeitsschutzgesetzes (JArbSchG) und individueller Skills/Präferenzen
- Einfacher Handy-Modus, installierbare PWA und optionale Web-Push-Mitteilungen
- Stempeluhr, Arbeitszeiterfassung und Soll/Ist-Jahrestabelle
- Krankmeldungen und Ortshelfer-Anfragen über Magic Links
- KI-gestützter Import von Belegungsinformationen
- Jahresplan für Gruppenbuchungen und wiederverwendbares Gruppenwissen mit Aufenthaltshistorie
- Abwesenheits- und Urlaubsverwaltung, E-Mail-Benachrichtigungen und Verwaltungsoberfläche

## Screenshots

### Mitarbeiter-Verwaltung (Slide-Over Drawer mit 3 Tabs & Präferenzen)
![Mitarbeiter bearbeiten im Slide-Over Drawer](docs/screenshots/02-mitarbeiter-drawer.png)

### Einfache Handy-Ansicht (PWA mit 1-Klick-Stempeluhr)
<p align="center">
  <img src="docs/screenshots/03-handy-ansicht.png" alt="Einfache Handy-Ansicht in DutyRoster" width="320">
</p>

### Arbeitszeiten & 12-Monats-Jahresübersicht
![Arbeitszeiten und 12-Monats-Jahresübersicht](docs/screenshots/04-arbeitszeiten-jahr.png)

## Schnellstart mit Docker Compose

Voraussetzungen: Docker Engine und Docker Compose v2.

```sh
cp .env.example .env
docker compose up --build -d
docker compose exec backend python manage.py seed_demo
```

`entrypoint.sh` führt `migrate` beim Start des Backend-Containers automatisch aus. Starte währenddessen keinen parallelen `docker compose exec backend python manage.py migrate`-Befehl: Warte, bis die Migrationen abgeschlossen sind, sonst kann der parallele Prozess mit `exit status 137` enden.

Öffne anschließend <http://127.0.0.1:8002>. Die Demo-Leitung meldet sich mit `leitung@example.org` und dem Wert aus `SEED_DEMO_PASSWORD` in `.env` an. Das Beispielpasswort ist nur für lokale Demos gedacht: vor produktiver Nutzung ändern, Demo-Konten entfernen und einen individuellen `SECRET_KEY` setzen.

## Lokal mit `uv`

Voraussetzungen: Python 3.14 und [`uv`](https://docs.astral.sh/uv/). Die Version ist in `.python-version` festgelegt, damit native OR-Tools-Abhängigkeiten verfügbar sind.

```sh
cp .env.example .env
uv sync
uv run python manage.py migrate
uv run python manage.py seed_demo
uv run python manage.py runserver 127.0.0.1:8002
```

Rufe <http://127.0.0.1:8002> auf und verwende die Demo-Zugangsdaten aus `.env`. Ohne `DATABASE_URL` nutzt die lokale Installation SQLite. Für einen eigenen Server müssen mindestens `DEBUG=false`, ein zufälliger `SECRET_KEY`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, HTTPS und E-Mail-Versand passend zur Umgebung konfiguriert werden.

## Konfiguration und Branding

Alle Installationswerte stehen kommentiert in `.env.example`. `SITE_NAME`, `SITE_SUBTITLE`, `ORG_NAME`, Datenschutzkontakt, Hosting-Hinweis und Impressums-URL lassen sich dort anpassen; ein leerer `IMPRINT_URL` blendet den Impressumslink aus. Das neutrale Teal-Theme verwendet `BRAND_COLOR_500`, `BRAND_COLOR_600` und `BRAND_COLOR_700` als sechsstellige HEX-Werte (zum Beispiel `#14b8a6`, `#0d9488` und `#0f766e`). Trage für die Vereinsfarbe jeweils einen eigenen HEX-Wert ein.

Die Datenschutzseite ist eine allgemeine Vorlage und keine Rechtsberatung. **Vor Produktiveinsatz an die eigene Organisation anpassen!** Ergänze insbesondere Verantwortliche, Kontakt, Hosting, Aufbewahrungsfristen und tatsächlich aktivierte Dienste.

## Tests und Checks

```sh
uv run python manage.py check
uv run python manage.py test
```

## Mitwirken

Fehlerberichte, Vorschläge und Pull Requests sind willkommen. Lies vor Beiträgen [`CONTRIBUTING.md`](CONTRIBUTING.md); bitte niemals echte Personen-, Gruppen- oder Zugangsdaten in Beispielen, Screenshots oder Tests einchecken.
