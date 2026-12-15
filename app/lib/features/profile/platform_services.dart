/// The device features the profile area needs, behind providers so that tests
/// can replace them.
library;

import 'package:file_picker/file_picker.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:image_picker/image_picker.dart';

import '../../files/picture_cache.dart';

enum PhotoSource { camera, gallery }

/// Returns the chosen photo, or null when the user cancelled.
typedef PickPhoto = Future<XFile?> Function(PhotoSource source);

/// The camera and gallery are opened through system activities, so the app asks
/// for no permission.
final pickPhotoProvider = Provider<PickPhoto>((ref) {
  return (source) => ImagePicker().pickImage(
    source: source == PhotoSource.camera
        ? ImageSource.camera
        : ImageSource.gallery,
    // The largest side the server keeps (receipts; avatars are made smaller).
    maxWidth: 2048,
    maxHeight: 2048,
    imageQuality: 90,
    requestFullMetadata: false,
  );
});

/// Removes what the picker leaves in the app cache for a picked photo.
typedef DiscardPhoto = Future<void> Function(XFile photo);

/// Asks the user where to save [bytes]. False when they cancelled.
typedef SaveFile = Future<bool> Function(String fileName, Uint8List bytes);

/// Android's "save as" screen (Storage Access Framework): the bytes go straight
/// to the chosen document, with no temporary file and no storage permission.
final saveFileProvider = Provider<SaveFile>((ref) {
  return (fileName, bytes) async =>
      await FilePicker.saveFile(fileName: fileName, bytes: bytes) != null;
});

/// How an avatar URL becomes an image.
final avatarImageProvider = Provider<ImageProvider<Object> Function(String url)>(
  (ref) => ref.watch(pictureCacheProvider).image,
);

/// How an event cover URL becomes an image.
final coverImageProvider = Provider<ImageProvider<Object> Function(String url)>(
  (ref) => ref.watch(pictureCacheProvider).image,
);

/// Android `FLAG_SECURE`: no screenshots, no screen recording and a blank
/// preview in the recent apps list while the newest screen that has a say
/// wants it: a screen under another one no longer counts once the upper one
/// allows screenshots.
class SecureWindow {
  static const MethodChannel channel = MethodChannel('dongino/secure_window');

  /// Oldest first.
  final _screens = <_WindowScreen>[];
  bool _secure = false;

  /// Protects the window until what it returns is passed to [release].
  Object acquire() {
    final screen = _WindowScreen(secure: true);
    _screens.add(screen);
    _update();
    return screen;
  }

  void release(Object screen) {
    _screens.remove(screen);
    _update();
  }

  /// Registers a screen that allows screenshots while [setCovers] says that it
  /// covers the ones below.
  Object allow() {
    final screen = _WindowScreen(secure: false);
    _screens.add(screen);
    return screen;
  }

  void setCovers(Object screen, {required bool covers}) {
    (screen as _WindowScreen).covers = covers;
    _update();
  }

  void removeAllowed(Object screen) {
    _screens.remove(screen);
    _update();
  }

  void _update() {
    final top = _screens.where((s) => s.secure || s.covers).lastOrNull;
    final secure = top?.secure ?? false;
    if (secure == _secure) return;
    _secure = secure;
    _set(secure);
  }

  Future<void> _set(bool secure) async {
    if (defaultTargetPlatform != TargetPlatform.android) return;
    try {
      await channel.invokeMethod<void>('setSecure', secure);
    } on MissingPluginException {
      // No native side (tests).
    }
  }
}

class _WindowScreen {
  _WindowScreen({required this.secure});

  final bool secure;
  bool covers = false;
}

final secureWindowProvider = Provider<SecureWindow>((ref) => SecureWindow());

/// Protects the window for as long as [child] is on screen.
class SecureScreen extends ConsumerStatefulWidget {
  const SecureScreen({required this.child, super.key});

  final Widget child;

  @override
  ConsumerState<SecureScreen> createState() => _SecureScreenState();
}

class _SecureScreenState extends ConsumerState<SecureScreen> {
  late final SecureWindow _window;
  late final Object _screen;

  @override
  void initState() {
    super.initState();
    _window = ref.read(secureWindowProvider);
    _screen = _window.acquire();
  }

  @override
  void dispose() {
    _window.release(_screen);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.child;
}

/// Allows screenshots of [child] although a screen below it is protected. Only
/// while its route covers the whole window: not during the way in or out.
class ScreenshotsAllowed extends ConsumerStatefulWidget {
  const ScreenshotsAllowed({required this.child, super.key});

  final Widget child;

  @override
  ConsumerState<ScreenshotsAllowed> createState() => _ScreenshotsAllowedState();
}

class _ScreenshotsAllowedState extends ConsumerState<ScreenshotsAllowed> {
  late final SecureWindow _window;
  late final Object _screen;
  Animation<double>? _route;

  @override
  void initState() {
    super.initState();
    _window = ref.read(secureWindowProvider);
    _screen = _window.allow();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final route = ModalRoute.of(context)?.animation;
    if (route == _route) return;
    _route?.removeStatusListener(_onStatus);
    _route = route?..addStatusListener(_onStatus);
    _onStatus(route?.status ?? AnimationStatus.completed);
  }

  void _onStatus(AnimationStatus status) =>
      _window.setCovers(_screen, covers: status == AnimationStatus.completed);

  @override
  void dispose() {
    _route?.removeStatusListener(_onStatus);
    _window.removeAllowed(_screen);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.child;
}
