import 'package:flutter/widgets.dart';

/// Material Symbols (Outlined) glyphs used by the shell, as `const IconData`
/// so release builds can tree-shake the bundled font.
abstract final class AppIcons {
  static const String _family = 'MaterialSymbolsOutlined';

  /// `celebration`
  static const IconData events = IconData(0xea65, fontFamily: _family);

  /// `account_balance_wallet`
  static const IconData settlement = IconData(0xe850, fontFamily: _family);

  /// `person`
  static const IconData profile = IconData(0xe7fd, fontFamily: _family);

  /// `add`
  static const IconData add = IconData(0xe145, fontFamily: _family);

  /// `visibility`
  static const IconData visibility = IconData(0xe8f4, fontFamily: _family);

  /// `visibility_off`
  static const IconData visibilityOff = IconData(0xe8f5, fontFamily: _family);

  /// `content_copy`
  static const IconData copy = IconData(0xe14d, fontFamily: _family);

  /// `warning`
  static const IconData warning = IconData(0xe002, fontFamily: _family);

  /// `cloud_off`
  static const IconData cloudOff = IconData(0xe2c1, fontFamily: _family);

  /// `edit`
  static const IconData edit = IconData(0xe3c9, fontFamily: _family);

  /// `lock`
  static const IconData lock = IconData(0xe897, fontFamily: _family);

  /// `devices`
  static const IconData devices = IconData(0xe1b1, fontFamily: _family);

  /// `smartphone`
  static const IconData smartphone = IconData(0xe32c, fontFamily: _family);

  /// `download`
  static const IconData download = IconData(0xf090, fontFamily: _family);

  /// `logout`
  static const IconData logout = IconData(0xe9ba, fontFamily: _family);

  /// `delete`
  static const IconData delete = IconData(0xe872, fontFamily: _family);

  /// `photo_camera`
  static const IconData camera = IconData(0xe412, fontFamily: _family);

  /// `photo_library`
  static const IconData gallery = IconData(0xe413, fontFamily: _family);

  /// `arrow_drop_down`
  static const IconData arrowDropDown = IconData(0xe5c5, fontFamily: _family);

  /// `check`
  static const IconData check = IconData(0xe5ca, fontFamily: _family);

  /// `group`
  static const IconData group = IconData(0xea21, fontFamily: _family);

  /// `key`
  static const IconData key = IconData(0xe73c, fontFamily: _family);

  /// `mail`
  static const IconData mail = IconData(0xe159, fontFamily: _family);

  /// `person_add`
  static const IconData personAdd = IconData(0xea4d, fontFamily: _family);

  /// `more_vert`
  static const IconData more = IconData(0xe5d4, fontFamily: _family);

  /// `share`
  static const IconData share = IconData(0xe80d, fontFamily: _family);

  /// `chevron_right`, mirrored in right-to-left layouts.
  static const IconData chevron = IconData(
    0xe5cc,
    fontFamily: _family,
    matchTextDirection: true,
  );
}
