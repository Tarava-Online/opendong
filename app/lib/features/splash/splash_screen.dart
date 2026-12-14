import 'package:flutter/material.dart';

import '../../theme/app_skin.dart';
import '../../theme/app_tokens.dart';
import '../../theme/brand_logo.dart';
import '../../theme/yalda_art.dart';

/// Shown while the stored session is read. It continues the Android splash.
class SplashScreen extends StatelessWidget {
  const SplashScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Scaffold(
      body: Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const BrandLogo(size: 192),
            SizedBox(height: tokens.spaceXl),
            const CircularProgressIndicator(),
            if (AppSkinTheme.of(context) == AppSkin.yalda) ...[
              SizedBox(height: tokens.spaceXl),
              const YaldaFruit(height: 96),
            ],
          ],
        ),
      ),
    );
  }
}
