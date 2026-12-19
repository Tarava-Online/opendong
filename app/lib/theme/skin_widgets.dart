/// The pictures of the skin around them; nothing in the classic skin.
library;

import 'package:flutter/material.dart';

import 'app_skin.dart';
import 'app_tokens.dart';
import 'app_typography.dart';
import 'remote_skin.dart';
import 'yalda_art.dart';

/// The greeting on the home and login screens.
class SkinBanner extends StatelessWidget {
  const SkinBanner({this.onFal, super.key});

  /// The Yalda banner shows a «take a fal» button when this is set. A seasonal
  /// skin from the server cannot be told to be Yalda, so it has none.
  final VoidCallback? onFal;

  @override
  Widget build(BuildContext context) {
    final theme = AppSkinTheme.maybeOf(context);
    return switch (theme?.skin) {
      AppSkin.yalda => YaldaBanner(onFal: onFal),
      AppSkin.seasonal => _ServerBanner(theme!.remote!),
      _ => const SizedBox.shrink(),
    };
  }
}

/// The picture for an empty place or the splash.
class SkinArt extends StatelessWidget {
  const SkinArt({required this.height, super.key});

  final double height;

  @override
  Widget build(BuildContext context) {
    final theme = AppSkinTheme.maybeOf(context);
    return switch (theme?.skin) {
      AppSkin.yalda => YaldaFruit(height: height),
      AppSkin.seasonal => _picture(theme!.remote!, height, context),
      _ => const SizedBox.shrink(),
    };
  }
}

Widget _picture(RemoteSkin skin, double height, BuildContext context) {
  final bytes = skin.image;
  if (bytes == null) return const SizedBox.shrink();
  final width = height * 1.6;
  return Image.memory(
    bytes,
    height: height,
    width: width,
    fit: BoxFit.contain,
    cacheWidth: (width * MediaQuery.devicePixelRatioOf(context)).round(),
    excludeFromSemantics: true,
    errorBuilder: (_, _, _) => const SizedBox.shrink(),
  );
}

class _ServerBanner extends StatelessWidget {
  const _ServerBanner(this.skin);

  final RemoteSkin skin;

  @override
  Widget build(BuildContext context) {
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final language = Localizations.localeOf(context).languageCode;
    return Container(
      padding: EdgeInsets.all(tokens.spaceLg),
      decoration: BoxDecoration(
        color: skin.bannerBackground,
        borderRadius: BorderRadius.circular(tokens.radiusXl),
      ),
      child: Row(
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  skin.title.forLocale(language),
                  style: AppTypography.headlineMd.copyWith(
                    color: skin.bannerTextColor,
                  ),
                ),
                SizedBox(height: tokens.spaceXs),
                Text(
                  skin.subtitle.forLocale(language),
                  style: AppTypography.bodySm.copyWith(
                    color: skin.bannerTextColor,
                  ),
                ),
              ],
            ),
          ),
          if (skin.image != null) ...[
            SizedBox(width: tokens.spaceSm),
            _picture(skin, 72, context),
          ],
        ],
      ),
    );
  }
}
