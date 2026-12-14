/// The app's skins. A skin changes colours and artwork, never the layout and
/// never the colours that carry meaning (credit, debt, error).
library;

import 'package:flutter/material.dart';
import 'package:shamsi_date/shamsi_date.dart';

enum AppSkin { classic, yalda }

/// What the user picked. [auto] follows the calendar.
enum SkinChoice { auto, classic, yalda }

/// The days around the longest night: 25 Azar to 3 Dey, both included. Reads
/// the calendar day [now] carries, so pass local time.
bool isYaldaSeason(DateTime now) {
  final day = Jalali.fromDateTime(now);
  return (day.month == 9 && day.day >= 25) || (day.month == 10 && day.day <= 3);
}

AppSkin resolveSkin(SkinChoice choice, DateTime now) => switch (choice) {
  SkinChoice.auto => isYaldaSeason(now) ? AppSkin.yalda : AppSkin.classic,
  SkinChoice.classic => AppSkin.classic,
  SkinChoice.yalda => AppSkin.yalda,
};

/// Lets a widget ask which skin the theme around it was built for.
@immutable
class AppSkinTheme extends ThemeExtension<AppSkinTheme> {
  const AppSkinTheme(this.skin);

  final AppSkin skin;

  static AppSkin of(BuildContext context) =>
      Theme.of(context).extension<AppSkinTheme>()?.skin ?? AppSkin.classic;

  @override
  AppSkinTheme copyWith({AppSkin? skin}) => AppSkinTheme(skin ?? this.skin);

  @override
  AppSkinTheme lerp(ThemeExtension<AppSkinTheme>? other, double t) =>
      other is AppSkinTheme && t >= 0.5 ? other : this;
}
