/// The home screen widget (QuickExpenseWidget in Kotlin), behind a provider so
/// that tests can replace it. The widget is only buttons: nothing about the
/// user, a group or an amount is ever handed to it.
library;

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

abstract interface class HomeWidgetPlatform {
  /// Reports that a button of the widget was tapped while the app runs.
  void listen(void Function() onTap);

  /// The tapped button that has not been taken yet: a category name, or an
  /// empty text for «+». Null when there is none.
  Future<String?> takeTap();

  /// Whether the launcher lets an app offer its widget.
  Future<bool> canPin();

  /// Opens the launcher's own question. False when it could not be asked.
  Future<bool> pin();
}

class ChannelHomeWidgetPlatform implements HomeWidgetPlatform {
  const ChannelHomeWidgetPlatform();

  static const MethodChannel channel = MethodChannel('dongino/home_widget');

  @override
  void listen(void Function() onTap) {
    if (!_android) return;
    channel.setMethodCallHandler((call) async {
      if (call.method == 'tapped') onTap();
    });
  }

  @override
  Future<String?> takeTap() => _ask<String>('takeTap');

  @override
  Future<bool> canPin() async => await _ask<bool>('canPin') ?? false;

  @override
  Future<bool> pin() async => await _ask<bool>('pin') ?? false;

  static bool get _android =>
      !kIsWeb && defaultTargetPlatform == TargetPlatform.android;

  Future<T?> _ask<T>(String method) async {
    if (!_android) return null;
    try {
      return await channel.invokeMethod<T>(method);
    } on MissingPluginException {
      // No native side (tests).
      return null;
    } on PlatformException {
      return null;
    }
  }
}

final homeWidgetPlatformProvider = Provider<HomeWidgetPlatform>(
  (ref) => const ChannelHomeWidgetPlatform(),
);

final canPinHomeWidgetProvider = FutureProvider.autoDispose<bool>(
  (ref) => ref.watch(homeWidgetPlatformProvider).canPin(),
);
