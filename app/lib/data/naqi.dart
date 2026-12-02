/// India CPCB NAQI, continuous (piecewise-linear, no gaps), capped at 500.
library;

import 'models.dart';

class NaqiResult {
  const NaqiResult(this.value, this.category, this.dominant);
  final int value;
  final AqiCategory category;

  /// 'pm25' or 'pm10'
  final String dominant;

  Aqi toAqi() => Aqi(value: value, category: category, dominant: dominant);

  @override
  String toString() => 'NaqiResult($value, ${category.label}, $dominant)';
}

// Concentration breakpoints (upper edges) and the AQI at each edge.
const List<double> _aqiEdges = [0, 50, 100, 200, 300, 400, 500];
const List<double> _pm25Edges = [0, 30, 60, 90, 120, 250, 380];
const List<double> _pm10Edges = [0, 50, 100, 250, 350, 430, 510];

double _subIndex(double c, List<double> edges) {
  if (c <= 0) return 0;
  for (var i = 1; i < edges.length; i++) {
    if (c <= edges[i]) {
      final f = (c - edges[i - 1]) / (edges[i] - edges[i - 1]);
      return _aqiEdges[i - 1] + f * (_aqiEdges[i] - _aqiEdges[i - 1]);
    }
  }
  return 500;
}

/// Sub-index for PM2.5 (ug/m3), continuous, unrounded.
double pm25SubIndex(double pm25) => _subIndex(pm25, _pm25Edges);

/// Sub-index for PM10 (ug/m3), continuous, unrounded.
double pm10SubIndex(double pm10) => _subIndex(pm10, _pm10Edges);

/// AQI = max sub-index of PM2.5 and PM10, rounded, 0..500.
/// Category is derived from the rounded value shown to the user.
NaqiResult naqi(double pm25, [double? pm10]) {
  final s25 = pm25SubIndex(pm25);
  final s10 = pm10 == null ? -1.0 : pm10SubIndex(pm10);
  final dominant = s10 > s25 ? 'pm10' : 'pm25';
  final v = (s10 > s25 ? s10 : s25).round().clamp(0, 500);
  return NaqiResult(v, AqiCategory.fromValue(v), dominant);
}
