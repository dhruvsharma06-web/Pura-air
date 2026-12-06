import 'package:flutter_test/flutter_test.dart';
import 'package:pura_air/data/models.dart';
import 'package:pura_air/data/naqi.dart';
import 'package:pura_air/screens/forecast_screen.dart';

ForecastPoint _p(int h, double mid, double lo, double hi, int aqi) =>
    ForecastPoint(
      horizonMin: h,
      pm25: mid,
      pm25Low: lo,
      pm25High: hi,
      aqi: aqi,
    );

void main() {
  test('forecast steps are AQI: model value kept, range from its PM2.5', () {
    // Coarse dust now = pm10 - pm25 = 20; the model uses pm10 = mid + 20.
    final mid = naqi(45, 65).value;
    final steps = aheadSteps([
      _p(10, 45, 40, 50, mid),
    ], pm25: 30, pm10: 50);
    expect(steps.single.h, 10);
    expect(steps.single.aqi, mid);
    expect(steps.single.low, naqi(40, 60).value);
    expect(steps.single.high, naqi(50, 70).value);
    expect(steps.single.low, lessThanOrEqualTo(steps.single.aqi));
    expect(steps.single.high, greaterThanOrEqualTo(steps.single.aqi));
  });

  test('range always contains the model AQI', () {
    final steps = aheadSteps([_p(30, 10, 9, 11, 120)], pm25: 10, pm10: 10);
    expect(steps.single.low, lessThanOrEqualTo(120));
    expect(steps.single.high, greaterThanOrEqualTo(120));
  });

  test('PM10 dominant room: AQI follows PM10 like the home screen', () {
    // pm25 20, pm10 200 -> PM10 sub-index wins (about 167).
    final now = naqi(20, 200).value;
    final steps = aheadSteps([
      _p(10, 20, 20, 20, now),
    ], pm25: 20, pm10: 200);
    expect(steps.single.low, now);
    expect(steps.single.high, now);
  });
}
