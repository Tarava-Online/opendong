import 'package:dongino/api/api_error.dart';

import 'fakes.dart';

/// A signed-in account whose age confirmation is a counter: no network. It
/// remembers whether it is confirmed, as the server would.
class AdultAuthSpy extends SignedInAuthController {
  int confirms = 0;
  int withdraws = 0;
  bool confirmed = false;

  /// When set, `confirmAdult` fails with it.
  ApiException? failure;

  /// Runs when the confirmation went through (the server's state changed).
  void Function()? onConfirm;

  @override
  Future<void> confirmAdult() async {
    final error = failure;
    if (error != null) throw error;
    confirms++;
    confirmed = true;
    onConfirm?.call();
  }

  @override
  Future<void> withdrawAdult() async {
    withdraws++;
    confirmed = false;
  }
}
