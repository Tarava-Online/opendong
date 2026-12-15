import 'package:dongino/features/profile/platform_services.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  testWidgets('the window stays protected whatever closes first', (
    tester,
  ) async {
    final calls = <bool>[];
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(SecureWindow.channel, (call) async {
      calls.add(call.arguments as bool);
      return null;
    });
    addTearDown(
      () => messenger.setMockMethodCallHandler(SecureWindow.channel, null),
    );
    final window = SecureWindow();
    final below = window.acquire();
    final photos = window.allow();
    window.setCovers(photos, covers: true);
    expect(calls, [true, false]);
    final above = window.acquire();
    expect(calls.last, isTrue);
    // The protected screen at the bottom goes: the one on top still counts.
    window.release(below);
    expect(calls.last, isTrue);
    window.release(above);
    expect(calls.last, isFalse);
    window.removeAllowed(photos);
    expect(calls, [true, false, true, false]);
  });
}
