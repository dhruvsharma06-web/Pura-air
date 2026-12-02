import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/air_repository.dart';
import '../data/models.dart';
import '../design/nav_strip.dart';
import '../design/air_stage.dart';
import '../design/tokens.dart';
import '../state/providers.dart';
import '../widgets/common.dart';
import 'control_screen.dart';
import 'devices_screen.dart';
import 'forecast_screen.dart';
import 'home_screen.dart';

class Shell extends ConsumerStatefulWidget {
  const Shell({super.key, this.initial = 0});
  final int initial;

  @override
  ConsumerState<Shell> createState() => _ShellState();
}

class _ShellState extends ConsumerState<Shell> with WidgetsBindingObserver {
  late int _index = widget.initial;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final repo = ref.read(airRepositoryProvider);
    if (state == AppLifecycleState.resumed) repo.resume();
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden) {
      repo.pause();
    }
  }

  /// Never lets a failed refresh escape as an unhandled error.
  Future<void> _retry() async {
    try {
      await ref.read(airRepositoryProvider).refresh();
    } catch (_) {
      // The devices stream already carries the error to the screen.
    }
  }

  Widget _body(Snapshot? s, AsyncValue<List<Snapshot>> list) {
    if (s != null || _index == 3) {
      return AnimatedSwitcher(
        duration: Motion.base,
        switchInCurve: Motion.ease,
        child: KeyedSubtree(
          key: ValueKey(_index),
          child: switch (_index) {
            0 => HomeScreen(onOpenForecast: () => setState(() => _index = 1)),
            1 => const ForecastScreen(),
            2 => const ControlScreen(),
            _ => const DevicesScreen(),
          },
        ),
      );
    }
    if (list.hasError) {
      final e = list.error;
      return ScreenBody(top: 92, children: [
        StateBox(
          title: 'Cannot load your devices',
          body: e is ApiException
              ? e.friendlyMessage
              : 'Something went wrong.',
          action: 'Try again',
          onAction: _retry,
        ),
      ]);
    }
    if (list.hasValue) {
      return ScreenBody(top: 92, children: [
        StateBox(
          title: 'Add your first Pura Air',
          body: 'You need the device ID and the claim code printed under '
              'the purifier.',
          action: 'Add a device',
          onAction: () => setState(() => _index = 3),
        ),
      ]);
    }
    return const ScreenBody(top: 430, children: [_Loading()]);
  }

  @override
  Widget build(BuildContext context) {
    ref.listen<ApiException?>(actionErrorProvider, (_, e) {
      if (e == null) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(SnackBar(
          behavior: SnackBarBehavior.floating,
          margin: const EdgeInsets.fromLTRB(Gap.edge, 0, Gap.edge, 108),
          content: Text(e.friendlyMessage),
        ));
      ref.read(actionErrorProvider.notifier).clear();
    });

    // Only the kind of state matters here; readings arrive every few seconds.
    ref.watch(devicesProvider.select((a) => (a.hasError, a.hasValue)));
    final list = ref.read(devicesProvider);
    final s = ref.watch(selectedSnapshotProvider);
    final t = context.air;
    final pad = MediaQuery.paddingOf(context);

    return AnnotatedRegion<SystemUiOverlayStyle>(
      value: (t.isDark ? SystemUiOverlayStyle.light : SystemUiOverlayStyle.dark)
          .copyWith(
        statusBarColor: Colors.transparent,
        systemNavigationBarColor: Colors.transparent,
        systemNavigationBarContrastEnforced: false,
      ),
      child: Scaffold(
        extendBody: true,
        resizeToAvoidBottomInset: false,
        body: Builder(
          builder: (context) => Stack(
            fit: StackFit.expand,
            children: [
              AirBackdrop(
                aqi: (s?.online ?? false) ? s?.aqi?.value : null,
              ),
              _body(s, list),
              Positioned(
                top: pad.top + Gap.m,
                left: Gap.edge,
                right: Gap.edge,
                child: Center(
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(maxWidth: 528),
                    child: const TopPill(),
                  ),
                ),
              ),
              Align(
                alignment: Alignment.bottomCenter,
                child: NavStrip(
                  index: _index,
                  onSelect: (i) => setState(() => _index = i),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _Loading extends StatelessWidget {
  const _Loading();

  @override
  Widget build(BuildContext context) {
    Widget bar(double w, double h) => Container(
          width: w,
          height: h,
          margin: const EdgeInsets.only(bottom: Gap.m),
          decoration: BoxDecoration(
            color: context.air.ink.withValues(alpha: .08),
            borderRadius: BorderRadius.circular(h / 2),
          ),
        );
    return Semantics(
      label: 'Loading your air',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [bar(150, 26), bar(260, 16), bar(220, 16)],
      ),
    );
  }
}
