# Demo guide (3 minutes)

Use the demo app (`flutter run`, backend `demo`). Rooms are simulated and marked "simulated" in the app. Say so at the start.

## Before you start

- Phone charged, app installed, brightness up. Open the app once to warm it up.
- Start from the Home tab. Bedroom should be first.

## Script

| Time | Do | Say |
|---|---|---|
| 0:00 | Home, Bedroom | "This is the Bedroom. The air is good. Value, category and the last update are on top. These rooms are simulated." |
| 0:25 | Switch to Workshop | "The Workshop is always smoky, so you can see bad air. The colour and category change. The fan is on." |
| 0:50 | Devices tab, pick Bedroom, trigger Cooking | "I start a cooking event in the Bedroom. The simulator skips ahead a few minutes." |
| 1:10 | Home | "PM2.5 is rising. The app says the likely cause. If it is not sure, it says Not sure yet." |
| 1:30 | Forecast tab | "This is the forecast for 10, 30 and 60 minutes with a range. It also says how many minutes until your alert level." |
| 2:00 | Control tab, Smart mode | "In Smart mode the fan reacts to the forecast, before the air is bad. The reason is written under the switch." |
| 2:20 | Switch a fan toggle | "Using a switch changes the mode to Manual. Smart takes over again when I pick it." |
| 2:40 | Back to Home | "Real hardware is built but not yet connected. The models were trained on real homes in India. We state their limits in the model card." |
| 3:00 | Stop | Questions |

## Backup plan

- App will not start: use the APK in `dist/` (latest `PuraAir-demo-*.apk`). It is the demo build.
- Phone fails: try an Android emulator, or Chrome (`flutter run -d chrome`, a web folder exists but was not a tested target). If neither works, show the screenshots in `docs/img/`.
- Trigger shows nothing: the simulator needs a few minutes. Press the trigger again, or use Workshop, which is already smoky.
- If the API mode demo is planned: start `tools\local\run.py` early and check `http://127.0.0.1:8000/ready`. If it fails, fall back to the demo app.
- Do not claim live data from a real device.

## Likely judge questions

1. **How accurate is the forecast, and how was it measured?**
   We compared the model with "same as now" and with a straight-line guess on homes the model never saw. The numbers are in the model card (3.6 for 10 minutes). Homes were chosen at the start, but we looked at test homes several times while building, so treat the numbers as a bit optimistic.

2. **What happens when the AI is wrong?**
   The app shows a range, not one number, and the fan rules also react to the current reading, not only the forecast. A wrong forecast can start the fan early or late, but in Smart mode a high reading (PM2.5 of 35 or more) turns the fan on.

3. **Why does the cause say "Not sure yet"?**
   The model only names a cause when its probability passes a bar, and the bar for smoke and dust is set so high they are not named today. We prefer silence to a wrong label.

4. **Is this real or simulated?**
   The models are trained on real indoor data. The rooms in the demo are simulated, and no real device is connected yet. The device bridge code exists and is tested with fakes only.

5. **What about privacy?**
   The app stores room readings, a device name, and a push token. No microphone, camera or location. Push logs show only a short hash of the user id, and the server deletes old readings after 30 days. Anonymous sign-in is not accepted in Firebase mode.

6. **What does it cost?**
   Local mode costs nothing. We have not deployed, so we have no real cloud bill. Firebase's free plan is the plan, and we have not measured the load. The hardware is an ESP32 with three sensors and two relays.

7. **What did you reuse?**
   Flutter, FastAPI, LightGBM, Firebase, and the public DALTON dataset. Weather and outdoor PM come from Open-Meteo and OpenAQ. Icons are Phosphor (MIT) and the font is Instrument Sans (OFL). The firmware is the team's existing 2.0.0.

8. **Can you use DALTON data in a product?**
   DALTON is AGPL-3.0 and non-commercial research. We need to re-check the licence before any commercial use.

9. **Why not use the cloud only? Why SQLite?**
   SQLite lets us run and test everything on one laptop with no account. Both stores share one interface, so Firestore comes later without changing the app.

10. **Is the AQI the official one?**
    It uses the Indian CPCB bands and sub-index maths. CPCB defines AQI on 24 hour means, we apply it to the latest reading and label it "instant".

11. **How do you stop someone reading another person's device?**
    Every device route checks ownership on the server, and the Firebase rules block direct reads. There are tests for this, but no outside penetration test has been done.

12. **What is not finished?**
    A real device is not connected, there is no Firebase project, push is untested on a phone, there is no iOS build and no HTTPS deployment. The table is in the README.
