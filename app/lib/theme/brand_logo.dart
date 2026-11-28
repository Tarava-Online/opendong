import 'package:flutter/material.dart';

/// The Dongino emblem: a round image, transparent outside the circle. The
/// launcher and splash images in android/ are cut from the same artwork.
class BrandLogo extends StatelessWidget {
  const BrandLogo({required this.size, super.key});

  static const asset = 'assets/brand/logo.png';

  final double size;

  @override
  Widget build(BuildContext context) => Image.asset(
    asset,
    width: size,
    height: size,
    filterQuality: FilterQuality.medium,
    // The app name next to it, or the splash itself, says what this is.
    excludeFromSemantics: true,
  );
}
