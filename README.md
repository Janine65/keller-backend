# Keller Organisator – Python Backend

FastAPI-Port des TypeScript/Express-Backends. Die Anmeldung verwendet Turnstile und verpflichtende Zwei-Faktor-Authentifizierung.

## Setup

Python >=3.15 ist erforderlich; validiert wird Python 3.15.2, auch als
Debian-Trixie-Slim-Docker-Laufzeit. FastAPI 0.165.2, Uvicorn 0.55.0,
SQLAlchemy 2.1.10 und gemeinsame Abhängigkeiten sind mit AMC angeglichen.
Cryptography 50.0.2 bleibt mit der von AMC verwendeten FastAPI-Mail-Version kompatibel.
Bestehende Umgebungen mit älterem Python müssen neu erstellt werden.

```bash
python3.15 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # Werte anpassen
```

## Start

```bash
uvicorn app.main:app --port 3000 --reload
```

Swagger-UI: http://localhost:3000/api-docs

## Tests

```bash
pip install -r requirements-dev.txt
NODE_ENV=development python -m unittest discover -s tests -v
```

Die Refresh-Tests verwenden Entwicklungstokens; die MFA-Tests setzen ihren
Produktionsmodus selbst und prüfen weiterhin die verpflichtende Zwei-Faktor-Anmeldung.

## Benutzer deaktivieren

Vor dem Rollout einmalig `scripts/0002-user-status.sql` auf der Keller-Datenbank
ausführen, danach Backend und Frontend aktualisieren. Bestehende Benutzer sind
zunächst aktiv. Deaktivierte Benutzer und ihre Daten bleiben erhalten, können
aber nicht angemeldet werden. Ihre bestehenden Sitzungen und begonnenen
Anmeldungen werden ungültig und bleiben auch nach einer Wiederaktivierung
ungültig. Der angemeldete Benutzer kann sich nicht selbst deaktivieren.

## Anmeldung mit Zwei-Faktor-Authentifizierung

Vor dem Rollout einmalig `scripts/0001-auth-mfa.sql` mit `psql` auf der
Keller-Datenbank ausführen und Backend und Frontend gemeinsam aktualisieren.
Bestehende Tokens werden ungültig. Die Token-Erneuerung unter `/refreshToken`
benötigt ein gültiges Token; eine Benutzer-ID allein reicht nicht aus.

Für den Login müssen `CLOUDFLARE_LOGIN_SITEKEY`, `CLOUDFLARE_LOGIN_SECRET`
und `CLOUDFLARE_LOGIN_HOSTNAME` gesetzt sein. Der Hostname muss dem von
Cloudflare zurückgegebenen Hostnamen des Frontends entsprechen. Für die
Ersteinrichtung sind die SMTP-Einstellungen in `.env.example` und eine
erreichbare E-Mail-Adresse pro Konto erforderlich.

`MFA_ENCRYPTION_KEY` ist ein persistenter Fernet-Schlüssel; erzeugen mit
`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
Den Schlüssel separat und sicher sichern. Bei Verlust sind gespeicherte
Authenticator-Geheimnisse nicht mehr nutzbar. Nach Bestätigung per E-Mail
wird die Authenticator-App per QR-Code oder manuellem Schlüssel eingerichtet.
Der QR-Code wird lokal im Browser erzeugt, ohne externen Dienst.
Die einmalig angezeigten Wiederherstellungscodes sicher aufbewahren.

Nur bei explizitem `NODE_ENV=development` ist 2FA deaktiviert; Turnstile bleibt
erforderlich. `APP_ENV=production` schliesst die Ausnahme aus. Entwicklungs-
Tokens sind in Produktion ungültig. Lokal ein geeignetes Cloudflare-Test-
Widget und den passenden Hostnamen konfigurieren; fehlende Konfiguration
sperrt den Login.

## Umgebungsvariablen

| Variable | Beschreibung | Default |
|---|---|---|
| `NODE_ENV` | development / production | development |
| `PORT` | Server-Port | 3000 |
| `ORIGIN` | CORS-Origin (Frontend-URL) | http://localhost:4200 |
| `CREDENTIALS` | CORS mit Cookies | true |
| `SECRET_KEY` | JWT-Secret; in Produktion mindestens 32 Bytes | Nur lokal: Keller Organisator |
| `DB_USER` / `DB_PASSWORD` / `DB_DATABASE` / `DB_HOST` / `DB_PORT` | Postgres-Verbindung | postgres / – / keller / localhost / 5439 |

`DB_PASSWORD` darf wie bisher ein CryptoJS-AES-verschlüsselter String (`U2FsdGVkX1...`) sein.

Zusätzliche Variablen für Turnstile, verschlüsselte 2FA-Geheimnisse und SMTP
stehen in `.env.example`.

## Docker

```bash
docker build -t keller-backend .
docker run --env-file .env -p 3000:3000 keller-backend
```
