import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/auth_service.dart';
import '../../design/glass.dart';
import '../../design/air_stage.dart';
import '../../design/tokens.dart';
import '../../state/auth_providers.dart';
import '../../widgets/common.dart';
import '../devices/device_sheets.dart';

final _emailRe = RegExp(r'^[^@\s]+@[^@\s]+\.[^@\s]+$');

String? validateEmail(String v) =>
    _emailRe.hasMatch(v.trim()) ? null : 'Enter a valid email address.';

String? validatePassword(String v, {required bool register}) {
  if (v.isEmpty) return 'Enter your password.';
  if (register && v.length < 6) return 'Use at least 6 characters.';
  return null;
}

/// Shows [child] when no sign-in is needed or a user is signed in, else the
/// sign-in screen.
class AuthGate extends ConsumerWidget {
  const AuthGate({super.key, required this.child});
  final Widget child;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    if (!ref.watch(authServiceProvider).requiresSignIn) return child;
    final user = ref.watch(authUserProvider);
    return user.when(
      data: (u) => u == null ? const SignInScreen() : child,
      loading: () => const SizedBox.shrink(),
      error: (_, _) => const SignInScreen(),
    );
  }
}

class SignInScreen extends ConsumerStatefulWidget {
  const SignInScreen({super.key});
  @override
  ConsumerState<SignInScreen> createState() => _SignInScreenState();
}

class _SignInScreenState extends ConsumerState<SignInScreen> {
  final _email = TextEditingController();
  final _password = TextEditingController();
  bool _register = false;
  bool _show = false;
  bool _busy = false;
  String? _emailError, _passwordError, _error, _info;

  @override
  void dispose() {
    _email.dispose();
    _password.dispose();
    super.dispose();
  }

  void _touch() {
    if (_emailError != null ||
        _passwordError != null ||
        _error != null ||
        _info != null) {
      setState(() {
        _emailError = _passwordError = _error = _info = null;
      });
    }
  }

  Future<void> _run(Future<void> Function(AuthService s) action) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
      _info = null;
    });
    try {
      await action(ref.read(authServiceProvider));
    } catch (e) {
      if (mounted) {
        setState(() => _error = e is AuthException
            ? e.friendlyMessage
            : 'Could not sign in. Please try again.');
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _submit() async {
    if (_busy) return;
    final e = validateEmail(_email.text);
    final p = validatePassword(_password.text, register: _register);
    if (e != null || p != null) {
      setState(() {
        _emailError = e;
        _passwordError = p;
        _error = _info = null;
      });
      return;
    }
    final email = _email.text.trim();
    final pw = _password.text;
    await _run((s) =>
        _register ? s.registerEmail(email, pw) : s.signInEmail(email, pw));
  }

  Future<void> _reset() async {
    if (_busy) return;
    final e = validateEmail(_email.text);
    if (e != null) {
      setState(() {
        _emailError = e;
        _error = _info = null;
      });
      return;
    }
    final email = _email.text.trim();
    await _run((s) async {
      await s.sendReset(email);
      if (mounted) setState(() => _info = 'Reset link sent to $email.');
    });
  }

  @override
  Widget build(BuildContext context) {
    final t = context.air;
    final pad = MediaQuery.paddingOf(context);
    final keys = MediaQuery.viewInsetsOf(context).bottom;
    return Scaffold(
      resizeToAvoidBottomInset: false,
      body: BackdropGroup(
        child: Stack(
          fit: StackFit.expand,
          children: [
            const AirBackdrop(aqi: null),
            SingleChildScrollView(
              keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
              padding: EdgeInsets.fromLTRB(
                  Gap.edge, pad.top + Gap.xl, Gap.edge, pad.bottom + keys + Gap.xl),
              child: Center(
                child: ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 420),
                  child: Glass(
                    strong: true,
                    padding: const EdgeInsets.all(Gap.xl),
                    child: AutofillGroup(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          Text('Pura Air', style: context.type.headlineMedium),
                          const SizedBox(height: Gap.xs),
                          Text(
                              _register
                                  ? 'Create an account to see your air.'
                                  : 'Sign in to see your air.',
                              style: context.type.bodyMedium),
                          const SizedBox(height: Gap.l),
                          Choice<bool>(
                            value: _register,
                            options: const {
                              false: 'Sign in',
                              true: 'Create account'
                            },
                            onChanged: (v) {
                              if (_busy) return;
                              setState(() {
                                _register = v;
                                _emailError = _passwordError = _error = _info = null;
                              });
                            },
                          ),
                          const SizedBox(height: Gap.l),
                          FieldBox(
                            key: const ValueKey('email'),
                            label: 'Email',
                            controller: _email,
                            enabled: !_busy,
                            error: _emailError,
                            onChanged: _touch,
                            keyboardType: TextInputType.emailAddress,
                            autofillHints: const [AutofillHints.email],
                          ),
                          const SizedBox(height: Gap.m),
                          FieldBox(
                            key: const ValueKey('password'),
                            label: 'Password',
                            controller: _password,
                            enabled: !_busy,
                            error: _passwordError,
                            onChanged: _touch,
                            obscure: !_show,
                            action: TextInputAction.done,
                            onSubmitted: _submit,
                            autofillHints: [
                              _register
                                  ? AutofillHints.newPassword
                                  : AutofillHints.password
                            ],
                            trailing: Pressable(
                              label: _show ? 'Hide password' : 'Show password',
                              onTap: () => setState(() => _show = !_show),
                              child: SizedBox(
                                width: 64,
                                height: 48,
                                child: Center(
                                  child: Text(_show ? 'Hide' : 'Show',
                                      style: context.type.labelMedium!
                                          .copyWith(color: t.accent)),
                                ),
                              ),
                            ),
                          ),
                          if (!_register)
                            Align(
                              alignment: Alignment.centerLeft,
                              child: TextAction('Forgot password?',
                                  onTap: _busy ? null : _reset),
                            ),
                          if (_info != null)
                            Padding(
                              padding: const EdgeInsets.only(top: Gap.s),
                              child: Semantics(
                                  liveRegion: true,
                                  child: Text(_info!,
                                      style: context.type.bodyMedium)),
                            ),
                          ErrorLine(_error),
                          const SizedBox(height: Gap.l),
                          AirButton(_register ? 'Create account' : 'Sign in',
                              busy: _busy, onTap: _submit),
                          const SizedBox(height: Gap.s),
                          AirButton('Continue with Google',
                              quiet: true,
                              onTap: _busy
                                  ? null
                                  : () => _run((s) => s.signInGoogle())),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
