import 'dart:async';

import 'package:dongino/billing/billing_client.dart';
import 'package:dongino/billing/channel_billing_client.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const channel = MethodChannel(ChannelBillingClient.channelName);
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  final client = ChannelBillingClient(channel, const Duration(milliseconds: 50));

  void answer(Future<Object?> Function(MethodCall call) handler) =>
      messenger.setMockMethodCallHandler(channel, handler);

  tearDown(() => messenger.setMockMethodCallHandler(channel, null));

  List<String> asked(MethodCall call) =>
      ((call.arguments as Map)['skus'] as List).cast<String>();

  final failed = throwsA(
    isA<BillingException>().having(
      (e) => e.failure,
      'failure',
      BillingFailure.failed,
    ),
  );

  test('a silent subscription list still returns the one-time price', () async {
    answer((call) {
      if (asked(call).first.startsWith('media_')) {
        return Completer<Object?>().future;
      }
      return Future.value([
        {'sku': 'chat_unlock', 'price': '0', 'title': 'chat'},
      ]);
    });
    final details = await client.skuDetails(['chat_unlock', 'media_30d']);
    expect(details.map((d) => d.sku), ['chat_unlock']);
  });

  test('a store that never answers ends as a failure', () async {
    answer((call) => Completer<Object?>().future);
    await expectLater(client.skuDetails(['chat_unlock', 'media_30d']), failed);
  });

  test('a silent connect fails and drops the connection', () async {
    final calls = <String>[];
    answer((call) {
      calls.add(call.method);
      return call.method == 'connect'
          ? Completer<Object?>().future
          : Future.value(null);
    });
    await expectLater(client.connect(), failed);
    expect(calls, ['connect', 'disconnect']);
  });
}
