# Firebase Setup — ZX OM FF PREMIUM (`tunament-4abb3`)

Firebase Web App configuration has been added to `static/js/firebase-config.js`.

## 1. Firebase Console Setup
1. Open [Firebase Console](https://console.firebase.google.com/) and select project **`tunament-4abb3`**.
2. Go to **Authentication → Sign-in method** and enable:
   - **Email/Password**
   - **Google**
3. Go to **Authentication → Settings → Authorized domains** and add:
   - `localhost`
   - `127.0.0.1`
   - `esprot-tunament-pro.onrender.com` (and any custom domain you use)

## 2. Server / Render Environment Variables
For server-side token verification & FCM push notifications:
1. In Firebase Console → **Project settings → Service accounts**, generate a private key JSON.
2. Keep that JSON private (never put it in `static/`).
3. On Render (or `.env`), set:
   - `FIREBASE_PROJECT_ID=tunament-4abb3`
   - `FIREBASE_SERVICE_ACCOUNT` (path to the JSON file) **or** `FIREBASE_CREDENTIALS_JSON` (raw JSON string).
