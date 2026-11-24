import 'package:flutter/widgets.dart';

import '../../l10n/gen/app_localizations.dart';
import '../../shell/placeholder_screen.dart';

class SettlementScreen extends StatelessWidget {
  const SettlementScreen({super.key});

  @override
  Widget build(BuildContext context) =>
      PlaceholderScreen(title: AppLocalizations.of(context).navSettlement);
}
