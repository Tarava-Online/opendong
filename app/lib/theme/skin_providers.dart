/// The chosen skin. It belongs to the phone, not to an account: ending a
/// session keeps it.
library;

import 'dart:typed_data';

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../auth/auth_providers.dart';
import '../storage/secure_key_value_store.dart';
import 'app_skin.dart';
import 'remote_skin_providers.dart';
import 'yalda_art.dart';

const String skinChoiceKey = 'app_skin';

/// The stored choice; [SkinChoice.auto] when there is none or it cannot be
/// read. Never throws: the app must start either way.
Future<SkinChoice> readSkinChoice(SecureKeyValueStore store) async {
  try {
    final name = await store.read(skinChoiceKey);
    return SkinChoice.values.asNameMap()[name] ?? SkinChoice.auto;
  } on Exception {
    return SkinChoice.auto;
  }
}

/// The choice read before the first frame (see main.dart).
final initialSkinChoiceProvider = Provider<SkinChoice>(
  (ref) => SkinChoice.auto,
);

/// The device's clock; tests replace it.
final skinClockProvider = Provider<DateTime Function()>((ref) => DateTime.now);

final skinChoiceProvider = NotifierProvider<SkinChoiceController, SkinChoice>(
  SkinChoiceController.new,
);

class SkinChoiceController extends Notifier<SkinChoice> {
  @override
  SkinChoice build() => ref.watch(initialSkinChoiceProvider);

  Future<void> select(SkinChoice choice) async {
    state = choice;
    try {
      await ref
          .read(secureKeyValueStoreProvider)
          .write(skinChoiceKey, choice.name);
    } on Exception {
      // The choice holds until the app is closed.
    }
  }
}

/// The skin to draw now. Asked again when the app comes back to the front, so
/// a phone left running changes with the calendar.
final appSkinProvider = Provider<AppSkin>((ref) {
  final listener = AppLifecycleListener(onResume: ref.invalidateSelf);
  ref.onDispose(listener.dispose);
  return resolveSkin(
    ref.watch(skinChoiceProvider),
    ref.watch(skinClockProvider)(),
    ref.watch(remoteSkinProvider),
  );
});

/// Draws the cover of the built-in Yalda skin; tests replace it.
final yaldaCoverProvider = Provider<Future<Uint8List> Function()>(
  (ref) => drawYaldaCover,
);

/// The default cover of a new event in the skin worn now; null in a skin
/// without one, as the classic skin.
Future<Uint8List?> defaultCover(WidgetRef ref) async =>
    switch (ref.read(appSkinProvider)) {
      AppSkin.classic => null,
      AppSkin.yalda => await ref.read(yaldaCoverProvider)(),
      AppSkin.seasonal => ref.read(remoteSkinProvider)?.cover,
    };
