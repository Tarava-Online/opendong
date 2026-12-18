import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/fakes.dart';
import '../helpers/profile.dart';
import '../helpers/test_app.dart';

const _state = Key('profile-adult-state');
const _action = Key('profile-adult-action');

/// The profile server: the confirmation is a flag that POST sets and DELETE
/// clears, and GET /me shows it.
ProfileFakes _fakes({required bool confirmed}) {
  late final ProfileFakes fakes;
  fakes = ProfileFakes((r) {
    if (r.path == '/v1/me/adult-confirmation') {
      fakes.me['adult_confirmed'] = r.method == 'POST';
      return jsonBody(r.method == 'POST' ? 200 : 204, null);
    }
    return errorBody(404, 'not_found');
  });
  if (confirmed) fakes.me['adult_confirmed'] = true;
  return fakes;
}

/// The list builds its rows lazily: scroll down to the row first.
Future<void> _reveal(WidgetTester tester) async {
  await tester.scrollUntilVisible(find.byKey(_state), 200);
  await tester.pumpAndSettle();
}

String _stateText(WidgetTester tester) =>
    tester.widget<Text>(find.byKey(_state)).data!;

void main() {
  setUpAll(loadAppFonts);

  testWidgets('not confirmed: «تأیید سن» opens the sheet and confirms', (
    tester,
  ) async {
    final fakes = _fakes(confirmed: false);
    await openProfile(tester, fakes);
    await _reveal(tester);
    expect(find.text('محتوای +۱۸'), findsOneWidget);
    expect(_stateText(tester), 'تأیید نشده');
    expect(authStateOf(tester).user!.adultConfirmed, isFalse);

    await tester.tap(find.byKey(_action));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('adult-sheet')), findsOneWidget);
    await tester.tap(find.byKey(const Key('adult-sheet-check')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('adult-sheet-confirm')));
    await tester.pumpAndSettle();

    final post = fakes.calls.single;
    expect(post.method, 'POST');
    expect(post.path, '/v1/me/adult-confirmation');
    expect(post.body, {'confirm': true});
    // The profile was read again.
    expect(authStateOf(tester).user!.adultConfirmed, isTrue);
    await _reveal(tester);
    expect(_stateText(tester), 'تأیید شده');
  });

  testWidgets('a cancelled sheet sends nothing', (tester) async {
    final fakes = _fakes(confirmed: false);
    await openProfile(tester, fakes);
    await _reveal(tester);
    await tester.tap(find.byKey(_action));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('adult-sheet-cancel')));
    await tester.pumpAndSettle();
    expect(fakes.calls, isEmpty);
    expect(_stateText(tester), 'تأیید نشده');
  });

  testWidgets('confirmed: «پس گرفتن» asks, then sends DELETE', (tester) async {
    final fakes = _fakes(confirmed: true);
    await openProfile(tester, fakes);
    await _reveal(tester);
    expect(_stateText(tester), 'تأیید شده');
    expect(find.text('پس گرفتن'), findsOneWidget);

    await tester.tap(find.byKey(_action));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('adult-withdraw-dialog')), findsOneWidget);
    // «انصراف»: nothing is sent.
    await tester.tap(find.text('انصراف'));
    await tester.pumpAndSettle();
    expect(fakes.calls, isEmpty);

    await tester.tap(find.byKey(_action));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('adult-withdraw-yes')));
    await tester.pumpAndSettle();
    final delete = fakes.calls.single;
    expect(delete.method, 'DELETE');
    expect(delete.path, '/v1/me/adult-confirmation');
    expect(authStateOf(tester).user!.adultConfirmed, isFalse);
    await _reveal(tester);
    expect(_stateText(tester), 'تأیید نشده');
  });
}
