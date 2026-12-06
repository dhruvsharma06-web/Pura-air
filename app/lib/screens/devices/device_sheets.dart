import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/air_repository.dart';
import '../../data/models.dart';
import '../../design/glass.dart';
import '../../design/icons.dart';
import '../../design/tokens.dart';
import '../../state/providers.dart';
import '../../widgets/common.dart';

const roomNames = <String, String>{
  'bedroom': 'Bedroom',
  'living': 'Living room',
  'kitchen': 'Kitchen',
  'office': 'Office',
  'other': 'Other',
};

final _deviceIdRe = RegExp(r'^[A-Za-z0-9_-]{3,40}$');
final _codeRe = RegExp(r'^[A-Za-z0-9]{8}$');

/// Validators return null when fine, else the message to show under the field.
String? validateName(String v) {
  final n = v.trim();
  if (n.isEmpty) return 'Enter a name.';
  if (n.length > 40) return 'Use 40 characters or fewer.';
  return null;
}

String? validateDeviceId(String v) => _deviceIdRe.hasMatch(v.trim())
    ? null
    : 'Use 3 to 40 letters, numbers, dashes or underscores.';

String? validateClaimCode(String v) =>
    v.trim().length < 4 ? 'Enter the claim code printed on the device.' : null;

String? validateShareCode(String v) => _codeRe.hasMatch(v.trim())
    ? null
    : 'Share codes have 8 letters and numbers.';

String friendly(Object e) => e is ApiException
    ? e.friendlyMessage
    : 'Something went wrong. Please try again.';

// ------------------------------------------------------------ small parts

class FieldBox extends StatelessWidget {
  const FieldBox({
    super.key,
    required this.label,
    required this.controller,
    this.error,
    this.hint,
    this.enabled = true,
    this.maxLength,
    this.caps = false,
    this.onChanged,
    this.action = TextInputAction.next,
    this.keyboardType,
    this.obscure = false,
    this.autofillHints,
    this.trailing,
    this.onSubmitted,
  });
  final String label;
  final TextEditingController controller;
  final String? error;
  final String? hint;
  final bool enabled;
  final int? maxLength;
  final bool caps;
  final VoidCallback? onChanged;
  final TextInputAction action;
  final TextInputType? keyboardType;
  final bool obscure;
  final Iterable<String>? autofillHints;
  final Widget? trailing;
  final VoidCallback? onSubmitted;

  @override
  Widget build(BuildContext context) {
    final t = context.air;
    OutlineInputBorder b(Color c, [double w = 1]) => OutlineInputBorder(
          borderRadius: BorderRadius.circular(16),
          borderSide: BorderSide(color: c, width: w),
        );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(label, style: context.type.labelMedium),
        const SizedBox(height: Gap.xs + 2),
        Semantics(
          label: label,
          child: TextField(
            controller: controller,
            enabled: enabled,
            maxLength: maxLength,
            textInputAction: action,
            keyboardType: keyboardType,
            obscureText: obscure,
            autofillHints: autofillHints,
            onSubmitted: onSubmitted == null ? null : (_) => onSubmitted!(),
            textCapitalization:
                caps ? TextCapitalization.characters : TextCapitalization.none,
            autocorrect: false,
            style: context.type.bodyLarge,
            cursorColor: t.accent,
            onChanged: (_) => onChanged?.call(),
            decoration: InputDecoration(
              hintText: hint,
              hintStyle: context.type.bodyMedium!.copyWith(color: t.inkFaint),
              errorText: error,
              errorMaxLines: 3,
              errorStyle: context.type.bodySmall!.copyWith(color: t.danger),
              counterText: '',
              suffixIcon: trailing,
              filled: true,
              fillColor: t.ink.withValues(alpha: t.isDark ? .10 : .07),
              contentPadding: const EdgeInsets.symmetric(
                  horizontal: Gap.l, vertical: Gap.m),
              constraints: const BoxConstraints(minHeight: 48),
              border: b(Colors.transparent),
              enabledBorder: b(Colors.transparent),
              disabledBorder: b(Colors.transparent),
              focusedBorder: b(t.accent, 1.6),
              errorBorder: b(t.danger),
              focusedErrorBorder: b(t.danger, 1.6),
            ),
          ),
        ),
      ],
    );
  }
}

class RoomPicker extends StatelessWidget {
  const RoomPicker({super.key, required this.value, required this.onChanged});
  final String value;
  final ValueChanged<String>? onChanged;

  @override
  Widget build(BuildContext context) {
    final t = context.air;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text('Room', style: context.type.labelMedium),
        const SizedBox(height: Gap.xs + 2),
        Wrap(
          spacing: Gap.s,
          runSpacing: Gap.s,
          children: [
            for (final e in roomNames.entries)
              Pressable(
                label: e.value,
                selected: e.key == value,
                onTap: onChanged == null ? null : () => onChanged!(e.key),
                child: Container(
                  constraints: const BoxConstraints(minHeight: 44),
                  padding: const EdgeInsets.symmetric(horizontal: Gap.l),
                  alignment: Alignment.center,
                  decoration: ShapeDecoration(
                    color: e.key == value
                        ? t.accent
                        : t.ink.withValues(alpha: t.isDark ? .10 : .07),
                    shape: RoundedSuperellipseBorder(
                        borderRadius: BorderRadius.circular(16)),
                  ),
                  child: Text(
                    e.value,
                    style: context.type.labelLarge!.copyWith(
                        color: e.key == value ? t.onAccent : t.ink),
                  ),
                ),
              ),
          ],
        ),
      ],
    );
  }
}

class ErrorLine extends StatelessWidget {
  const ErrorLine(this.text, {super.key});
  final String? text;

  @override
  Widget build(BuildContext context) {
    if (text == null) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(top: Gap.m),
      child: Semantics(
        liveRegion: true,
        child: Text(text!,
            style: context.type.bodyMedium!.copyWith(color: context.air.danger)),
      ),
    );
  }
}

class TextAction extends StatelessWidget {
  const TextAction(this.text, {super.key, required this.onTap, this.danger = false, this.label});
  final String text;
  final String? label;
  final VoidCallback? onTap;
  final bool danger;

  @override
  Widget build(BuildContext context) {
    final t = context.air;
    return Pressable(
      label: label ?? text,
      onTap: onTap,
      child: Container(
        constraints: const BoxConstraints(minHeight: 48, minWidth: 48),
        alignment: Alignment.center,
        padding: const EdgeInsets.symmetric(horizontal: Gap.m),
        child: Text(text,
            textAlign: TextAlign.center,
            style: context.type.labelLarge!
                .copyWith(color: danger ? t.danger : t.accent)),
      ),
    );
  }
}

class SheetDivider extends StatelessWidget {
  const SheetDivider({super.key});
  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.symmetric(vertical: Gap.l),
        child: Divider(height: 1, thickness: 1, color: context.air.hairline),
      );
}

// ----------------------------------------------------------- add a device

void showAddDeviceSheet(BuildContext context) =>
    showGlassSheet<void>(context, (_) => const AddDeviceSheet());

class AddDeviceSheet extends ConsumerStatefulWidget {
  const AddDeviceSheet({super.key});
  @override
  ConsumerState<AddDeviceSheet> createState() => _AddDeviceSheetState();
}

class _AddDeviceSheetState extends ConsumerState<AddDeviceSheet> {
  bool _shared = false;
  bool _busy = false;
  String _room = 'bedroom';
  final _id = TextEditingController();
  final _claim = TextEditingController();
  final _name = TextEditingController();
  final _code = TextEditingController();
  final Map<String, String> _errors = {};
  String? _server;

  @override
  void dispose() {
    _id.dispose();
    _claim.dispose();
    _name.dispose();
    _code.dispose();
    super.dispose();
  }

  void _touch() {
    if (_errors.isNotEmpty || _server != null) {
      setState(() {
        _errors.clear();
        _server = null;
      });
    }
  }

  Future<void> _submit() async {
    if (_busy) return;
    final errs = <String, String>{};
    if (_shared) {
      final e = validateShareCode(_code.text);
      if (e != null) errs['code'] = e;
    } else {
      for (final (k, e) in [
        ('device_id', validateDeviceId(_id.text)),
        ('claim_code', validateClaimCode(_claim.text)),
        ('name', validateName(_name.text)),
      ]) {
        if (e != null) errs[k] = e;
      }
    }
    if (errs.isNotEmpty) {
      setState(() {
        _errors
          ..clear()
          ..addAll(errs);
        _server = null;
      });
      return;
    }
    setState(() {
      _busy = true;
      _errors.clear();
      _server = null;
    });
    final repo = ref.read(airRepositoryProvider);
    final selected = ref.read(selectedDeviceIdProvider.notifier);
    try {
      final snap = _shared
          ? await repo.join(_code.text.trim().toUpperCase())
          : await repo.claim(
              deviceId: _id.text.trim(),
              claimCode: _claim.text.trim(),
              name: _name.text.trim(),
              room: _room,
            );
      selected.select(snap.deviceId);
      if (mounted) Navigator.of(context).pop();
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        if (e is ApiException && e.code == 'INVALID_INPUT') {
          for (final d in e.details) {
            final f = d['field'];
            if (f is String && _fieldKnown(f)) {
              _errors[f] = e.friendlyMessage;
            }
          }
        }
        if (_errors.isEmpty) _server = friendly(e);
      });
    }
  }

  bool _fieldKnown(String f) => _shared
      ? f == 'code'
      : const {'device_id', 'claim_code', 'name'}.contains(f);

  @override
  Widget build(BuildContext context) {
    final on = !_busy;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text('Add a device', style: context.type.titleLarge),
        const SizedBox(height: Gap.m),
        Choice<bool>(
          value: _shared,
          options: const {false: 'New device', true: 'Shared code'},
          onChanged: (v) {
            if (_busy) return;
            setState(() {
              _shared = v;
              _errors.clear();
              _server = null;
            });
          },
        ),
        const SizedBox(height: Gap.l),
        if (_shared) ...[
          Text('Ask the owner to share the device. The code works once '
              'and lasts 10 minutes.',
              style: context.type.bodyMedium),
          const SizedBox(height: Gap.m),
          FieldBox(
            key: const ValueKey('code'),
            label: 'Share code',
            hint: '8 letters and numbers',
            controller: _code,
            enabled: on,
            caps: true,
            maxLength: 8,
            error: _errors['code'],
            onChanged: _touch,
            action: TextInputAction.done,
          ),
        ] else ...[
          FieldBox(
            key: const ValueKey('device_id'),
            label: 'Device ID',
            hint: 'For example PA-001',
            controller: _id,
            enabled: on,
            maxLength: 40,
            error: _errors['device_id'],
            onChanged: _touch,
          ),
          const SizedBox(height: Gap.m),
          FieldBox(
            key: const ValueKey('claim_code'),
            label: 'Claim code',
            hint: 'Printed on the device',
            controller: _claim,
            enabled: on,
            error: _errors['claim_code'],
            onChanged: _touch,
          ),
          const SizedBox(height: Gap.m),
          FieldBox(
            key: const ValueKey('name'),
            label: 'Name',
            hint: 'For example Bedroom',
            controller: _name,
            enabled: on,
            maxLength: 40,
            error: _errors['name'],
            onChanged: _touch,
            action: TextInputAction.done,
          ),
          const SizedBox(height: Gap.m),
          RoomPicker(
              value: _room,
              onChanged: on ? (r) => setState(() => _room = r) : null),
        ],
        ErrorLine(_server),
        const SizedBox(height: Gap.l),
        AirButton(
          _shared ? 'Join device' : 'Add device',
          busy: _busy,
          onTap: _submit,
        ),
      ],
    );
  }
}

// ------------------------------------------------------------ manage sheet

void showManageDeviceSheet(BuildContext context, String deviceId) =>
    showGlassSheet<void>(context, (_) => ManageDeviceSheet(deviceId: deviceId));

class ManageDeviceSheet extends ConsumerStatefulWidget {
  const ManageDeviceSheet({super.key, required this.deviceId});
  final String deviceId;
  @override
  ConsumerState<ManageDeviceSheet> createState() => _ManageDeviceSheetState();
}

class _ManageDeviceSheetState extends ConsumerState<ManageDeviceSheet> {
  final _name = TextEditingController();
  String _room = 'other';
  bool _seeded = false;
  bool _confirming = false;
  bool _saving = false, _sharing = false, _removing = false;
  bool _copied = false;
  String? _nameError, _saveError, _shareError, _peopleError, _removeError;
  ShareCode? _code;
  List<Member>? _members;
  bool _membersLoading = false;

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  Snapshot? get _snap {
    for (final s in ref.read(devicesProvider).value ?? const <Snapshot>[]) {
      if (s.deviceId == widget.deviceId) return s;
    }
    return null;
  }

  Future<void> _loadMembers() async {
    setState(() {
      _membersLoading = true;
      _peopleError = null;
    });
    try {
      final m = await ref.read(airRepositoryProvider).members(widget.deviceId);
      if (mounted) setState(() => _members = m);
    } catch (e) {
      if (mounted) setState(() => _peopleError = friendly(e));
    } finally {
      if (mounted) setState(() => _membersLoading = false);
    }
  }

  Future<void> _save() async {
    if (_saving) return;
    final err = validateName(_name.text);
    if (err != null) {
      setState(() => _nameError = err);
      return;
    }
    setState(() {
      _saving = true;
      _nameError = null;
      _saveError = null;
    });
    try {
      await ref.read(airRepositoryProvider).rename(widget.deviceId,
          name: _name.text.trim(), room: _room);
      if (mounted) Navigator.of(context).pop();
    } catch (e) {
      if (mounted) setState(() => _saveError = friendly(e));
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Future<void> _share() async {
    if (_sharing) return;
    setState(() {
      _sharing = true;
      _shareError = null;
      _copied = false;
    });
    try {
      final c = await ref.read(airRepositoryProvider).share(widget.deviceId);
      if (mounted) setState(() => _code = c);
    } catch (e) {
      if (mounted) setState(() => _shareError = friendly(e));
    } finally {
      if (mounted) setState(() => _sharing = false);
    }
  }

  Future<void> _copy() async {
    await Clipboard.setData(ClipboardData(text: _code!.code));
    if (mounted) setState(() => _copied = true);
  }

  Future<void> _removeMember(Member m) async {
    setState(() => _peopleError = null);
    try {
      await ref
          .read(airRepositoryProvider)
          .removeMember(widget.deviceId, m.uid);
      if (!mounted) return;
      await _loadMembers();
    } catch (e) {
      if (mounted) setState(() => _peopleError = friendly(e));
    }
  }

  Future<void> _removeDevice() async {
    if (_removing) return;
    setState(() {
      _removing = true;
      _removeError = null;
    });
    try {
      await ref.read(airRepositoryProvider).remove(widget.deviceId);
      if (mounted) Navigator.of(context).pop();
    } catch (e) {
      if (mounted) {
        setState(() {
          _removing = false;
          _removeError = friendly(e);
        });
      }
    }
  }

  static String _clock(DateTime d) {
    final l = d.toLocal();
    return '${l.hour.toString().padLeft(2, '0')}:'
        '${l.minute.toString().padLeft(2, '0')}';
  }

  @override
  Widget build(BuildContext context) {
    ref.watch(devicesProvider);
    final s = _snap;
    if (s == null) {
      return Text('This device is no longer in your list.',
          style: context.type.bodyMedium);
    }
    final owner = s.role == Role.owner;
    if (!_seeded) {
      _seeded = true;
      _name.text = s.name;
      _room = roomNames.containsKey(s.room) ? s.room : 'other';
      if (owner) Future.microtask(_loadMembers);
    }
    if (_confirming) return _confirm(context, s, owner);
    final t = context.air;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(s.name, style: context.type.titleLarge),
        const SizedBox(height: Gap.xs),
        Text(owner ? 'You own this device.' : 'Shared with you.',
            style: context.type.bodyMedium),
        if (owner) ...[
          const SizedBox(height: Gap.l),
          Text('Name and room', style: context.type.titleMedium),
          const SizedBox(height: Gap.m),
          FieldBox(
            key: const ValueKey('rename'),
            label: 'Name',
            controller: _name,
            enabled: !_saving,
            maxLength: 40,
            error: _nameError,
            onChanged: () {
              if (_nameError != null) setState(() => _nameError = null);
            },
            action: TextInputAction.done,
          ),
          const SizedBox(height: Gap.m),
          RoomPicker(
              value: _room,
              onChanged: _saving ? null : (r) => setState(() => _room = r)),
          ErrorLine(_saveError),
          const SizedBox(height: Gap.m),
          AirButton('Save changes', busy: _saving, onTap: _save),
          const SheetDivider(),
          Text('Share this device', style: context.type.titleMedium),
          const SizedBox(height: Gap.xs),
          Text('Make a code for someone in your home. It works once and '
              'lasts 10 minutes.',
              style: context.type.bodyMedium),
          const SizedBox(height: Gap.m),
          if (_code != null) ...[
            Semantics(
              container: true,
              label: 'Share code ${_code!.code.split('').join(' ')}',
              excludeSemantics: true,
              child: FittedBox(
                fit: BoxFit.scaleDown,
                alignment: Alignment.centerLeft,
                child: Text(
                  '${_code!.code.substring(0, 4)}  ${_code!.code.substring(4)}',
                  key: const ValueKey('share_code'),
                  style: context.type.displayMedium!
                      .copyWith(letterSpacing: 6, color: t.ink),
                ),
              ),
            ),
            const SizedBox(height: Gap.xs),
            Text('Valid until ${_clock(_code!.expiresAt)}. One use.',
                style: context.type.bodySmall),
            const SizedBox(height: Gap.s),
            Align(
              alignment: Alignment.centerLeft,
              child: TextAction(_copied ? 'Copied' : 'Copy code',
                  label: 'Copy share code', onTap: _copy),
            ),
          ],
          ErrorLine(_shareError),
          const SizedBox(height: Gap.s),
          AirButton(_code == null ? 'Create share code' : 'Create a new code',
              quiet: true, busy: _sharing, onTap: _share),
          const SheetDivider(),
          Text('People with access', style: context.type.titleMedium),
          const SizedBox(height: Gap.s),
          if (_membersLoading && _members == null)
            Text('Loading', style: context.type.bodyMedium)
          else
            for (final m in _members ?? const <Member>[])
              Row(
                children: [
                  Icon(PhosphorIconsRegular.user, color: t.inkSoft, size: 20),
                  const SizedBox(width: Gap.m),
                  Expanded(
                    child: Text(
                      m.role == Role.owner ? 'You (owner)' : 'Member ${m.uid}',
                      style: context.type.bodyLarge,
                    ),
                  ),
                  if (m.role != Role.owner)
                    TextAction('Remove',
                        label: 'Remove ${m.uid} from ${s.name}',
                        danger: true,
                        onTap: () => _removeMember(m)),
                ],
              ),
          ErrorLine(_peopleError),
        ],
        const SheetDivider(),
        AirButton(owner ? 'Remove this device' : 'Leave this device',
            quiet: true,
            danger: true,
            onTap: () => setState(() => _confirming = true)),
      ],
    );
  }

  Widget _confirm(BuildContext context, Snapshot s, bool owner) => Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(owner ? 'Remove ${s.name}?' : 'Leave ${s.name}?',
              style: context.type.titleLarge),
          const SizedBox(height: Gap.s),
          Text(
            owner
                ? 'This releases ${s.deviceId} from your account and removes '
                    'everyone you shared it with. You can add it again later '
                    'with its claim code.'
                : 'You will stop seeing ${s.name}. The owner can share a new '
                    'code if you want to rejoin.',
            style: context.type.bodyMedium,
          ),
          ErrorLine(_removeError),
          const SizedBox(height: Gap.l),
          AirButton(owner ? 'Remove device' : 'Leave device',
              danger: true, busy: _removing, onTap: _removeDevice),
          const SizedBox(height: Gap.s),
          AirButton('Keep device',
              quiet: true,
              onTap: _removing ? null : () => setState(() => _confirming = false)),
        ],
      );
}
