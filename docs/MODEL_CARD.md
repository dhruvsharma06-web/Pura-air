# Model card: Pura Air forecast and cause models

Versions: forecast `fc-1.0.0`, cause `cz-1.0.0`. All numbers come from `ai/reports/forecast_final.json` and `ai/reports/cause.json`.

## Purpose

- Forecast: predict PM2.5 in a room 10, 30 and 60 minutes ahead, with a low and high value, so the app can warn early and the fan can start early.
- Cause: say what probably made PM2.5 rise: cooking, smoke or dust. It may say "Not sure yet".
- They support the purifier controls and the app. They are not a medical tool and not a certified instrument.

## Data

- Training data: DALTON, 1-minute indoor air readings from homes and other sites in India (AGPL-3.0, non-commercial research). Rows: train 245,302, valid 37,176, calibration 17,537, test 38,051.
- Cause labels come from the diaries of the people in the DALTON study (what they wrote about cooking, smoke and so on). Diary labels are noisy: people forget, round times, and write late. A label does not prove the cause.
- Outdoor PM (OpenAQ) and weather (Open-Meteo) for Mumbai are used only to build simulated rooms.
- Simulated rooms (`ai/pura_ai/simulate.py`) are made with a simple room model. We tested whether adding them to training helps. It did not: validation error was 7.68 with simulated rooms and 7.65 with real data only. So the shipped models are trained on real data only, and no score comes from simulated rooms.
- Our own sensors (PMS7003, SCD40, MQ135) have not produced any training or test data.

## Method

- Forecast: LightGBM, one model per horizon (10, 30, 60 min) and per percentile (10, 50, 90). Features: current PM2.5, changes over the last 1 to 120 minutes, rolling mean, spread, min and max. A calibration offset per horizon widens the range.
- Target: the 5-minute mean PM2.5 around the horizon time.
- Baselines for comparison: persistence (same as now) and a straight line from recent change.
- Cause: LightGBM classifier on the same kind of features, trained on diary events. It only runs when PM2.5 is clearly rising. A label is shown only if its probability passes a threshold: 0.81 for cooking, and 1.1 (never) for smoke and dust.
- A dilated convolution network (3 seeds, best epochs [10, 10, 9]) is blended in with weight 0.15, 0.25 and 0.35 at 10, 30 and 60 min. Validation homes chose the weights. The gain over LightGBM alone is small (test MAE 3.61 to 3.60, 5.09 to 5.07, 6.36 to 6.32).

## Splits

- Split by site (home), not by random rows. Sites are listed in `ai/reports/forecast.json` and in `ai/models/fc_meta.json`.
- Train, validation (choose settings), calibration (set range width), test (final score).
- Cause is scored by whole diary event, not by minute.
- Important and honest: test homes were looked at several times during development. We changed features and settings after seeing test scores. So the test numbers are not clean, and are probably a little too good. A fresh set of homes, or our own device, would be a cleaner check.

## Results

Forecast, test homes, MAE in ug/m3 (lower is better):

| Horizon | Model | Persistence | Straight line | Skill vs persistence |
|---|---|---|---|---|
| 10 min | 3.6 | 4.9 | 5.5 | 26% (95% CI 23 to 28%) |
| 30 min | 5.1 | 7.1 | 9.4 | 28% (95% CI 26 to 31%) |
| 60 min | 6.3 | 8.8 | 13.6 | 28% (95% CI 25 to 31%) |

Range coverage (share of true values inside low to high): 10 min 91%, 30 min 91%, 60 min 93%.

The range was set to cover 80%, so it is wider than it needs to be on these homes.

Where the gain comes from: when air is already bad (PM2.5 above 120) the 30 min error is 27 against 81 for persistence. In clean air the gain is small. The average error is also driven by rare spikes: the median error is 0.7, 1.4 and 2.3. R2 is 0.54, 0.46 and 0.43.

Early warning, 30 min ahead, while PM2.5 is still under 60 (1200 real crossings in 29,545 moments): the middle forecast warned 403 times, 56% were right, and it caught 19% of the crossings. The upper range caught 71% but only 18% of those warnings were right. Most rises start with a person doing something, which no sensor can see coming.

Cause, test events: accuracy 70%, macro F1 over classes present 0.35. Per class precision and recall: cooking 49% / 87%, smoke 0% / 0%, dust 0% / 0%. Number of test events per class: normal 346, cooking 118, smoke 4, dust 1.

When the app does name cooking: right 62% of the time in new homes (91 cases), and 84% in homes it has learned from (353 cases). Many 'unexplained' rises are probably cooking that nobody wrote down, so the true figure may be higher, but we cannot show that.

Check the sample size beside every number. Smoke and dust have very few events, so their scores are weak evidence.

## Limits

- Trained on one dataset of mostly small indoor sites in India. A different home, sensor, or cooking style can behave differently.
- Big spikes are hard to predict. A forecast cannot know that someone will light a stove in 5 minutes.
- Errors are larger at longer horizons. The range is a guide, not a guarantee.
- Cause: only cooking can be named today. Smoke and dust are never shown. `outdoor` is in the API but no model predicts it. Most labelled events are in a few homes.
- Different PM sensors read differently. DALTON used its own sensors, we use a PMS7003. We have not compared them.
- AQI uses the CPCB bands on the latest reading, not 24 hour means.
- The models have not been tested on a real Pura Air device.

## Misuse and safe use

- Do not use it for health decisions, medical advice, or safety alarms (for example fire or gas). The MQ135 value is raw and not calibrated.
- Do not present simulated rooms as real measurements.
- Do not use DALTON-trained models in a commercial product before the licence is checked.
- Do not show a cause as fact. Show it as "likely", and keep the "Not sure yet" state.
- Re-check results on new homes before changing thresholds.
