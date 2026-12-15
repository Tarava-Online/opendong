/// A season the server offers (GET /v1/skin). Everything in it is checked
/// here again: a skin that fails any rule is not worn at all.
library;

import 'dart:typed_data';

import 'package:flutter/material.dart';

import 'app_colors.dart';
import 'contrast.dart';

/// The longest a server skin may last, in days.
const int maxSkinDays = 45;
const int _maxText = 60;

const List<String> _roles = [
  'primary', 'onPrimary', 'primaryContainer', 'onPrimaryContainer', //
  'tertiary', 'onTertiary', 'tertiaryContainer', 'onTertiaryContainer',
  'surface', 'surfaceDim', 'surfaceBright', 'surfaceContainerLowest',
  'surfaceContainerLow', 'surfaceContainer', 'surfaceContainerHigh',
  'surfaceContainerHighest', 'onSurface', 'onSurfaceVariant', 'outline',
  'outlineVariant', 'inverseSurface', 'onInverseSurface', 'inversePrimary',
];

/// (text, background) pairs that must stay readable.
const List<(String, String)> _pairs = [
  ('onPrimary', 'primary'),
  ('onPrimaryContainer', 'primaryContainer'),
  ('onTertiary', 'tertiary'),
  ('onTertiaryContainer', 'tertiaryContainer'),
  ('onSurface', 'surface'),
  ('onSurface', 'surfaceContainerLowest'),
  ('onSurfaceVariant', 'surfaceContainer'),
  ('onInverseSurface', 'inverseSurface'),
  ('primary', 'surfaceContainerLowest'),
];

@immutable
class SkinText {
  const SkinText({required this.fa, required this.en});

  final String fa;
  final String en;

  String forLocale(String languageCode) => languageCode == 'fa' ? fa : en;
}

@immutable
class RemoteSkin {
  const RemoteSkin({
    required this.id,
    required this.from,
    required this.to,
    required this.light,
    required this.dark,
    required this.bannerBackground,
    required this.bannerTextColor,
    required this.title,
    required this.subtitle,
    this.imageSha256,
    this.image,
    this.coverSha256,
    this.cover,
  });

  final String id;

  /// Calendar days, both included.
  final DateTime from;
  final DateTime to;

  final ColorScheme light;
  final ColorScheme dark;
  final Color bannerBackground;
  final Color bannerTextColor;
  final SkinText title;
  final SkinText subtitle;
  final String? imageSha256;
  final Uint8List? image;

  /// The default cover of a new event.
  final String? coverSha256;
  final Uint8List? cover;

  /// Whether the calendar day [now] carries is one of the skin's days.
  bool isOn(DateTime now) {
    final day = DateTime.utc(now.year, now.month, now.day);
    return !day.isBefore(from) && !day.isAfter(to);
  }

  RemoteSkin withImage(Uint8List bytes) => _with(image: bytes);

  RemoteSkin withCover(Uint8List bytes) => _with(cover: bytes);

  RemoteSkin _with({Uint8List? image, Uint8List? cover}) => RemoteSkin(
    id: id,
    from: from,
    to: to,
    light: light,
    dark: dark,
    bannerBackground: bannerBackground,
    bannerTextColor: bannerTextColor,
    title: title,
    subtitle: subtitle,
    imageSha256: imageSha256,
    image: image ?? this.image,
    coverSha256: coverSha256,
    cover: cover ?? this.cover,
  );

  /// Null when [json] is not a skin this app may wear.
  static RemoteSkin? tryParse(Object? json) {
    try {
      return _parse(json! as Map<String, Object?>);
    } on _Refused {
      return null;
    } on TypeError {
      return null;
    } on FormatException {
      return null;
    }
  }

  static RemoteSkin _parse(Map<String, Object?> json) {
    final from = _day(json['from']! as String);
    final to = _day(json['to']! as String);
    final days = to.difference(from).inDays;
    if (days < 0 || days >= maxSkinDays) throw const _Refused();
    final banner = json['banner']! as Map<String, Object?>;
    final background = _colour(banner['background']);
    final text = _colour(banner['text']);
    if (contrastRatio(text, background) < 4.5) throw const _Refused();
    final sha = _sha(banner['image']);
    return RemoteSkin(
      id: json['id']! as String,
      from: from,
      to: to,
      light: _scheme(AppColors.light, json['light']! as Map<String, Object?>),
      dark: _scheme(AppColors.dark, json['dark']! as Map<String, Object?>),
      bannerBackground: background,
      bannerTextColor: text,
      title: _text(banner['title']),
      subtitle: _text(banner['subtitle']),
      imageSha256: sha,
      // Not sent by a server before 0.11.1.
      coverSha256: _sha(json['cover']),
    );
  }

  static String? _sha(Object? value) {
    if (value == null) return null;
    if (value is! String || !RegExp(r'^[0-9a-f]{64}$').hasMatch(value)) {
      throw const _Refused();
    }
    return value;
  }

  static DateTime _day(String text) {
    final match = RegExp(r'^(\d{4})-(\d{2})-(\d{2})$').firstMatch(text);
    if (match == null) throw const _Refused();
    return DateTime.utc(
      int.parse(match[1]!),
      int.parse(match[2]!),
      int.parse(match[3]!),
    );
  }

  static Color _colour(Object? value) {
    if (value is! String || !RegExp(r'^#[0-9A-Fa-f]{6}$').hasMatch(value)) {
      throw const _Refused();
    }
    return Color(0xFF000000 | int.parse(value.substring(1), radix: 16));
  }

  static SkinText _text(Object? value) {
    final map = value! as Map<String, Object?>;
    String one(String key) {
      final text = map[key]! as String;
      if (text.isEmpty || text.runes.length > _maxText) throw const _Refused();
      return text;
    }

    return SkinText(fa: one('fa'), en: one('en'));
  }

  /// [base] with the skin's roles. `secondary*` (credit) and `error*` (debt)
  /// always stay those of [base].
  static ColorScheme _scheme(ColorScheme base, Map<String, Object?> json) {
    final c = {for (final role in _roles) role: _colour(json[role])};
    final scheme = base.copyWith(
      primary: c['primary'],
      onPrimary: c['onPrimary'],
      primaryContainer: c['primaryContainer'],
      onPrimaryContainer: c['onPrimaryContainer'],
      tertiary: c['tertiary'],
      onTertiary: c['onTertiary'],
      tertiaryContainer: c['tertiaryContainer'],
      onTertiaryContainer: c['onTertiaryContainer'],
      surface: c['surface'],
      surfaceDim: c['surfaceDim'],
      surfaceBright: c['surfaceBright'],
      surfaceContainerLowest: c['surfaceContainerLowest'],
      surfaceContainerLow: c['surfaceContainerLow'],
      surfaceContainer: c['surfaceContainer'],
      surfaceContainerHigh: c['surfaceContainerHigh'],
      surfaceContainerHighest: c['surfaceContainerHighest'],
      onSurface: c['onSurface'],
      onSurfaceVariant: c['onSurfaceVariant'],
      outline: c['outline'],
      outlineVariant: c['outlineVariant'],
      inverseSurface: c['inverseSurface'],
      onInverseSurface: c['onInverseSurface'],
      inversePrimary: c['inversePrimary'],
    );
    for (final (text, back) in _pairs) {
      if (contrastRatio(c[text]!, c[back]!) < 4.5) throw const _Refused();
    }
    for (final fixed in [scheme.secondary, scheme.error]) {
      for (final role in _roles.where((r) => r.startsWith('surface'))) {
        if (contrastRatio(fixed, c[role]!) < 4.5) throw const _Refused();
      }
    }
    for (final role in _roles.where((r) => r.startsWith('surface'))) {
      if (contrastRatio(c['onSurface']!, c[role]!) < 4.5) {
        throw const _Refused();
      }
    }
    return scheme;
  }
}

class _Refused implements Exception {
  const _Refused();
}
