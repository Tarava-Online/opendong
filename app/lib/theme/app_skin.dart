/// The app's skins. A skin changes colours and artwork, never the layout and
/// never the colours that carry meaning (credit, debt, error).
library;

import 'package:flutter/material.dart';
import 'package:shamsi_date/shamsi_date.dart';

import 'remote_skin.dart';

/// [seasonal] is the one the server offers.
enum AppSkin { classic, yalda, seasonal }

/// What the user picked. [auto] follows the calendar and the server.
enum SkinChoice { auto, classic, yalda }

/// The days around the longest night: 25 Azar to 3 Dey, both included. Reads
/// the calendar day [now] carries, so pass local time.
bool isYaldaSeason(DateTime now) {
  final day = Jalali.fromDateTime(now);
  return (day.month == 9 && day.day >= 25) || (day.month == 10 && day.day <= 3);
}

AppSkin resolveSkin(SkinChoice choice, DateTime now, [RemoteSkin? remote]) =>
    switch (choice) {
  SkinChoice.auto => remote != null && remote.isOn(now)
      ? AppSkin.seasonal
      : isYaldaSeason(now)
      ? AppSkin.yalda
      : AppSkin.classic,
  SkinChoice.classic => AppSkin.classic,
  SkinChoice.yalda => AppSkin.yalda,
};

/// Lets a widget ask which skin the theme around it was built for.
@immutable
class AppSkinTheme extends ThemeExtension<AppSkinTheme> {
  const AppSkinTheme(this.skin, {this.remote});

  final AppSkin skin;

  /// Set when [skin] is [AppSkin.seasonal].
  final RemoteSkin? remote;

  static AppSkinTheme? maybeOf(BuildContext context) =>
      Theme.of(context).extension<AppSkinTheme>();

  /// Whether the theme around [context] has a greeting and pictures.
  static bool isDecorated(BuildContext context) =>
      (maybeOf(context)?.skin ?? AppSkin.classic) != AppSkin.classic;

  @override
  AppSkinTheme copyWith({AppSkin? skin, RemoteSkin? remote}) =>
      AppSkinTheme(skin ?? this.skin, remote: remote ?? this.remote);

  @override
  AppSkinTheme lerp(ThemeExtension<AppSkinTheme>? other, double t) =>
      other is AppSkinTheme && t >= 0.5 ? other : this;
}
