# Firmware change (needed for the secure rules)

The new database rules block anonymous sign-in on purpose. Today the firmware calls
`Firebase.signUp` with an empty email, which makes an anonymous user. That will now fail
with permission denied. Each device must sign in with its OWN email and password account.

## What you do once per device
1. In Firebase Authentication, create a user for the device (for example `pa-001@devices.yourdomain.example`) with a long random password.
2. Copy that user's UID.
3. In Realtime Database, add `device_accounts/PA-001` = that UID (use the console or the server).
   Clients can never write this node.

## cloud_client.cpp: minimal change
Keep the email and password out of git. Use `secrets.h` (add it to `.gitignore`) or NVS Preferences.

```cpp
// secrets.h  (git-ignored)
#define DEVICE_EMAIL    "pa-001@devices.yourdomain.example"
#define DEVICE_PASSWORD "long-random-password"
```

```cpp
#include "secrets.h"
// ...
// OLD (anonymous, now blocked):
//   Firebase.signUp(&config, &auth, "", "");
// NEW:
auth.user.email    = DEVICE_EMAIL;
auth.user.password = DEVICE_PASSWORD;
// then call Firebase.begin(&config, &auth) as you do now.
```

With NVS instead of `secrets.h`:
```cpp
Preferences prefs;
prefs.begin("cloud", true);
static String em = prefs.getString("email", "");
static String pw = prefs.getString("pass", "");
prefs.end();
auth.user.email = em.c_str();
auth.user.password = pw.c_str();
```
Do not call `signUp` any more. Do not print the password to Serial.

## What the device may write
- `devices/PA-001/sensors`, `state`, `status`: only the known fields, numbers in range.
- `devices/PA-001/controls`: `{mode: ECO|POWER|SMART, source: "device", updated_at: number}`. Always include all three.
- It can read `controls` and `forecast`. It cannot write `forecast`.
- Any extra field is rejected, so do not add new fields without changing `database.rules.json`.

Ranges: co2 0-10000, temperature -40..85, humidity 0-100, pm1 and pm25 0-1000, pm10 0-2000,
mq135_raw 0-4095, counter and timestamp >= 0. `fan` and `mist` must be true/false. Firmware
`status` fields: `online` (bool), `lastSeen` (number), `firmware` (text, up to 32 chars).

## Warning: two different AQI scales
The device screen computes the OLD US AQI. The app and server use India CPCB. The same air
will show different numbers on the device and in the app. Replace `calculateAQI` in `aqi.cpp`
with this CPCB version so they match (the app still labels its value "instant", not the 24 h mean):

```cpp
static float cpcbSub(float c, const float *bp, const float *ai, int n) {
  if (c < 0) c = 0;
  if (c >= bp[n - 1]) return ai[n - 1];
  for (int i = 1; i < n; i++) {
    if (c <= bp[i]) {
      return ai[i - 1] + (ai[i] - ai[i - 1]) * (c - bp[i - 1]) / (bp[i] - bp[i - 1]);
    }
  }
  return ai[n - 1];
}

int calculateAQI(float pm25, float pm10) {
  static const float bp25[] = {0, 30, 60, 90, 120, 250, 380};
  static const float bp10[] = {0, 50, 100, 250, 350, 430, 510};
  static const float ai[]   = {0, 50, 100, 200, 300, 400, 500};
  float a = cpcbSub(pm25, bp25, ai, 7);
  float b = cpcbSub(pm10, bp10, ai, 7);
  float v = a > b ? a : b;
  if (v > 500) v = 500;
  return (int)(v + 0.5f);
}
```
Keep your existing function signature if it differs (for example if it takes only PM2.5). Also update
any colour or label thresholds on the screen to the CPCB bands: Good 0-50, Satisfactory 51-100,
Moderate 101-200, Poor 201-300, Very Poor 301-400, Severe 401-500.
