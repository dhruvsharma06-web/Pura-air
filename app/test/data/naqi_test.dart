import 'package:flutter_test/flutter_test.dart';
import 'package:pura_air/data/models.dart';
import 'package:pura_air/data/naqi.dart';

void main() {
  test('PM2.5 band edges are continuous', () {
    expect(naqi(0).value, 0);
    expect(naqi(30.0).value, 50);
    expect(naqi(30.0).category, AqiCategory.good);
    expect(naqi(30.05).value, 50); // 50.08 rounds to 50
    expect(naqi(45).value, 75);
    expect(naqi(60.0).value, 100);
    expect(naqi(60.0).category, AqiCategory.satisfactory);
    expect(naqi(60.05).value, 100); // 100.17
    expect(naqi(61).value, 103);
    expect(naqi(61).category, AqiCategory.moderate);
    expect(naqi(90).value, 200);
    expect(naqi(120).value, 300);
    expect(naqi(250).value, 400);
    expect(naqi(250).category, AqiCategory.veryPoor);
  });

  test('PM10 band edges', () {
    expect(naqi(0, 50).value, 50);
    expect(naqi(0, 100).value, 100);
    expect(naqi(0, 250).value, 200);
    expect(naqi(0, 350).value, 300);
    expect(naqi(0, 430).value, 400);
  });

  test('dominant, cap and categories', () {
    expect(naqi(30, 200).dominant, 'pm10');
    expect(naqi(100, 80).dominant, 'pm25');
    expect(naqi(5000, 9000).value, 500);
    expect(naqi(5000).category, AqiCategory.severe);
    expect(naqi(-3).value, 0);
    expect(AqiCategory.fromValue(51), AqiCategory.satisfactory);
    expect(AqiCategory.fromValue(201), AqiCategory.poor);
    expect(AqiCategory.fromValue(301), AqiCategory.veryPoor);
    expect(AqiCategory.fromValue(401), AqiCategory.severe);
  });

  test('monotonic across the range', () {
    var last = -1;
    for (var c = 0.0; c < 600; c += 0.5) {
      final v = naqi(c, c * 1.5).value;
      expect(v, greaterThanOrEqualTo(last));
      last = v;
    }
  });
}
