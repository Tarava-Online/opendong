import 'package:flutter/material.dart';

import '../../api/api_error.dart';
import '../../l10n/gen/app_localizations.dart';
import '../auth/auth_error_text.dart';

/// A yes/no dialog; true only when the user confirmed.
Future<bool> confirmDialog(
  BuildContext context, {
  required String title,
  required String confirmLabel,
  String? body,
}) async {
  final confirmed = await showDialog<bool>(
    context: context,
    builder: (context) => AlertDialog(
      title: Text(title),
      content: body == null ? null : Text(body),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(false),
          child: Text(AppLocalizations.of(context).cancelButton),
        ),
        FilledButton(
          onPressed: () => Navigator.of(context).pop(true),
          child: Text(confirmLabel),
        ),
      ],
    ),
  );
  return confirmed ?? false;
}

/// Replaces whatever snack bar is showing with [message].
void showMessage(BuildContext context, String message) {
  ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(message)));
}

void showApiError(BuildContext context, ApiException error) =>
    showMessage(context, authErrorText(AppLocalizations.of(context), error));
