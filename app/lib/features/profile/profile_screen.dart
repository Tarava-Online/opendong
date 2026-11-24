import 'package:flutter/widgets.dart';

import '../../l10n/gen/app_localizations.dart';
import '../../shell/placeholder_screen.dart';

class ProfileScreen extends StatelessWidget {
  const ProfileScreen({super.key});

  @override
  Widget build(BuildContext context) =>
      PlaceholderScreen(title: AppLocalizations.of(context).navProfile);
}
