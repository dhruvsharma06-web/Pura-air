# Set up your own Firebase project for Pura Air

The free Spark plan is enough. Never share your service account key or commit it.

## 1. Create the project
1. Go to https://console.firebase.google.com and click **Add project**.
2. Name it (for example `pura-air-yourname`). You can turn Google Analytics off.

## 2. Turn on sign-in
1. Open **Build > Authentication > Get started**.
2. In **Sign-in method**, enable **Email/Password**.
3. Enable **Google** too. Pick a support email and save.
4. Do not enable Anonymous. The rules deny anonymous users anyway.

## 3. Create the database
1. Open **Build > Firestore Database > Create database**.
2. Choose **Production mode** and a region near you.

## 4. Add the Android app
1. In **Project settings > Your apps**, click the Android icon.
2. Android package name: `com.puraair.pura_air`
3. Get your SHA-1 (needed for Google sign-in). In PowerShell:
   ```
   keytool -list -v -alias androiddebugkey -keystore "$env:USERPROFILE\.android\debug.keystore" -storepass android -keypass android
   ```
   Copy the `SHA1:` line. If Flutter is set up, `cd app\android; .\gradlew signingReport` also shows it.
4. Paste the SHA-1 into the app settings in the console.
5. Download `google-services.json` and put it in `app/android/app/`.

## 5. Make a service account key for the server
1. **Project settings > Service accounts > Generate new private key**.
2. Save the file OUTSIDE the project folder, for example `C:\Users\you\secrets\pura-air-key.json`.
3. Set the path (PowerShell, current window):
   ```
   $env:FIREBASE_CREDENTIALS_PATH = "C:\Users\you\secrets\pura-air-key.json"
   ```
   To keep it for later windows: `setx FIREBASE_CREDENTIALS_PATH "C:\Users\you\secrets\pura-air-key.json"`
4. Run the server with `STORE=firestore`.

## 6. Deploy the rules (you run this)
```
cd firebase
npm install
npx firebase login
npx firebase use --add        # pick your project
npx firebase deploy --only firestore:rules,firestore:indexes
```

## 7. Test the rules locally (no login needed)
```
cd firebase
npm test
```
Java 8 or newer works because firebase-tools is pinned to 10.9.2 here. Also deploy the Realtime Database rules (database.rules.json) and read FIRMWARE_CHANGE.md.

## 8. Run the app with Firebase
The app needs no `google-services.json`. Firebase is off unless you ask for it. Take the values from **Project settings > Your apps** (API key, App ID, project ID, sender ID) and **Authentication > Sign-in method > Google > Web client ID** (this is `GOOGLE_SERVER_CLIENT_ID`).
```
cd app
flutter run --dart-define=BACKEND=firebase --dart-define=API_URL=http://10.0.2.2:8000 ^
  --dart-define=FIREBASE_API_KEY=... --dart-define=FIREBASE_APP_ID=... ^
  --dart-define=FIREBASE_PROJECT_ID=... --dart-define=FIREBASE_SENDER_ID=... ^
  --dart-define=GOOGLE_SERVER_CLIENT_ID=...
```
(In PowerShell use a backtick instead of `^`.) If a value is missing the app shows a setup screen that names it. `BACKEND=demo` (default) and `BACKEND=api` never start Firebase. Google sign-in needs the debug SHA-1 from step 4. The notification prompt appears only when you turn on alerts.
