/// The device features the profile area needs, behind providers so that tests
/// can replace them.
library;

import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:image_picker/image_picker.dart';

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

/// Removes the copy of a picked photo that the picker leaves in the app cache.
typedef DiscardPhoto = Future<void> Function(XFile photo);

final discardPhotoProvider = Provider<DiscardPhoto>((ref) {
  return (photo) async {
    if (photo.path.isEmpty) return;
    try {
      await File(photo.path).delete();
    } on FileSystemException {
      // Already gone; the system clears the cache eventually.
    }
  };
});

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
  (ref) => NetworkImage.new,
);

/// How an event cover URL becomes an image: in the memory cache only.
final coverImageProvider = Provider<ImageProvider<Object> Function(String url)>(
  (ref) => NetworkImage.new,
);

/// Android `FLAG_SECURE`: no screenshots, no screen recording and a blank
/// preview in the recent apps list while at least one holder is active.
class SecureWindow {
  static const MethodChannel channel = MethodChannel('dongino/secure_window');

  int _holders = 0;

  void acquire() {
    if (_holders++ == 0) _set(true);
  }

  void release() {
    if (_holders == 0) return;
    if (--_holders == 0) _set(false);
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

  @override
  void initState() {
    super.initState();
    _window = ref.read(secureWindowProvider)..acquire();
  }

  @override
  void dispose() {
    _window.release();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.child;
}
