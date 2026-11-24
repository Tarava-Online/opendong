import 'package:flutter/widgets.dart';

import '../../l10n/gen/app_localizations.dart';
import '../../shell/placeholder_screen.dart';

class EventsScreen extends StatelessWidget {
  const EventsScreen({super.key});

  @override
  Widget build(BuildContext context) =>
      PlaceholderScreen(title: AppLocalizations.of(context).navEvents);
}
