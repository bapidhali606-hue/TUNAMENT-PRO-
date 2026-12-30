# ZX OM FF — Esports Tournament Platform

A responsive Flask tournament platform with player accounts, tournaments, wallet/reward points, leaderboard, support tickets, admin management and Firebase Cloud Messaging integration. SQLite is configured as the persistent default database; SQLAlchemy also accepts a hosted database URL through `DATABASE_URL`.

## Setup

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS/Termux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` before first launch. Set a unique `SECRET_KEY`, `DEFAULT_ADMIN_EMAIL`, and a strong `DEFAULT_ADMIN_PASSWORD` (12+ characters). Do not commit or share `.env`. The application intentionally does not create an administrator account when credentials are missing.

```bash
python -m py_compile app.py models.py config.py backup_database.py
python app.py
```

Open `http://127.0.0.1:5000`. The SQLite database is stored at `instance/tournament.db`. Existing records are preserved and the startup migration adds missing columns without dropping tables.

## Database backup

```bash
python backup_database.py
```

Backups are written to `backups/`. Keep backups outside the public web root and store an additional copy securely. For production HTTPS, set `COOKIE_SECURE=true`.

## Firebase notifications

The Android `google-services.json` file is not a web push service-account credential. For server-side FCM broadcasts, place a Firebase Admin SDK service-account file at `firebase_key.json` (or adapt `fcm_helper.py` to a secure secret-mounted path). Never publish that file. Configure the web push flow separately with Firebase Web app configuration and VAPID credentials if browser push subscriptions are required.
