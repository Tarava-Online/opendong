import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'app.dart';
import 'push/push_background.dart';
import 'push/push_platform.dart';
import 'storage/secure_key_value_store.dart';
import 'theme/remote_skin_providers.dart';
import 'theme/skin_providers.dart';

// Android starts this entry point by name: exporting it keeps its library in
// the build.
export 'push/instant_main.dart' show instantPushMain;

Future<void> main(List<String> args) async {
  WidgetsFlutterBinding.ensureInitialized();
  final push = createPushPlatform();
  // Sets the message callbacks; registers nothing.
  unawaited(push.distributor.start().catchError((Object _) {}));
  // Started only to deliver a push: no app, so nothing reads the session.
  if (isPushBackgroundStart(args)) return;
  // Before the first frame, so the splash already wears the right skin.
  final skin = await readSkinChoice(const FlutterSecureKeyValueStore());
  final remoteSkin = await deviceSkinCache().read();
  runApp(
    ProviderScope(
      overrides: [
        pushPlatformProvider.overrideWithValue(push),
        initialSkinChoiceProvider.overrideWithValue(skin),
        initialRemoteSkinProvider.overrideWithValue(remoteSkin),
      ],
      child: const DonginoApp(),
    ),
  );
}
