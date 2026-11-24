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
}
