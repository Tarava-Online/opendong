/// The pictures of an event: its cover and the faces on its card.
library;

import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../api/event_models.dart';
import '../../expenses/receipt_services.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../auth/auth_error_text.dart';
import '../profile/platform_services.dart';
import '../profile/profile_widgets.dart';

/// Height of a cover, on a card, on the event screen and in the form.
const double kCoverHeight = 128;

/// A new cover from [source], downscaled like a receipt and held in memory
/// only; the picker's files are deleted. Null when the user backed out, or
/// when it failed, which is said here.
Future<Uint8List?> pickCoverBytes(
  BuildContext context,
  WidgetRef ref,
  PhotoSource source,
) async {
  final l10n = AppLocalizations.of(context);
  final pick = ref.read(pickPhotoProvider);
  final prepare = ref.read(prepareReceiptProvider);
  final discard = ref.read(discardReceiptFilesProvider);
  try {
    final photo = await pick(source);
    if (photo == null) return null;
    try {
      return await prepare(photo);
    } finally {
      await discard(photo);
    }
  } on ApiException catch (e) {
    if (context.mounted) showMessage(context, authErrorText(l10n, e));
  } on Exception {
    // No camera app, or the photo could not be read.
    if (context.mounted) showMessage(context, l10n.photoPickFailed);
  }
  return null;
}

/// What the event menu's cover entry can do.
enum CoverChange { gallery, camera, remove }

Future<CoverChange?> chooseCoverChange(
  BuildContext context, {
  required bool canRemove,
}) {
  final l10n = AppLocalizations.of(context);
  return showModalBottomSheet<CoverChange>(
    context: context,
    useRootNavigator: true,
    builder: (context) => SafeArea(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          ListTile(
            leading: const Icon(AppIcons.gallery),
            title: Text(l10n.chooseFromGallery),
            onTap: () => Navigator.of(context).pop(CoverChange.gallery),
          ),
          ListTile(
            leading: const Icon(AppIcons.camera),
            title: Text(l10n.takePhoto),
            onTap: () => Navigator.of(context).pop(CoverChange.camera),
          ),
          if (canRemove)
            ListTile(
              leading: const Icon(AppIcons.close),
              title: Text(l10n.removeCover),
              onTap: () => Navigator.of(context).pop(CoverChange.remove),
            ),
        ],
      ),
    ),
  );
}

Widget _coverPlaceholder(BuildContext context) {
  final scheme = Theme.of(context).colorScheme;
  return ColoredBox(
    color: scheme.surfaceContainerHigh,
    child: Center(
      child: Icon(AppIcons.gallery, color: scheme.onSurfaceVariant),
    ),
  );
}

/// A cover behind a presigned, short-lived URL. A failed load shows the
/// placeholder until the event is fetched again.
class CoverImage extends ConsumerWidget {
  const CoverImage({required this.url, super.key});

  final String url;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    // Decoded no wider than the screen: a list holds many of them.
    final width =
        (MediaQuery.sizeOf(context).width *
                MediaQuery.devicePixelRatioOf(context))
            .round();
    return SizedBox(
      height: kCoverHeight,
      width: double.infinity,
      child: Image(
        image: ResizeImage(ref.watch(coverImageProvider)(url), width: width),
        fit: BoxFit.cover,
        excludeFromSemantics: true,
        // Every fetch signs a new URL: keep the picture while it loads.
        gaplessPlayback: true,
        frameBuilder: (context, child, frame, _) =>
            frame == null ? _coverPlaceholder(context) : child,
        // The error names the URL: it is not shown or logged.
        errorBuilder: (context, error, stackTrace) =>
            _coverPlaceholder(context),
      ),
    );
  }
}

/// The form's cover: a preview, and buttons to choose or remove it.
class CoverField extends StatelessWidget {
  const CoverField({
    required this.bytes,
    required this.url,
    required this.onPick,
    required this.onRemove,
    super.key,
  });

  /// A newly picked picture; it wins over [url].
  final Uint8List? bytes;

  /// The stored cover.
  final String? url;

  /// Null while busy.
  final VoidCallback? onPick;
  final VoidCallback? onRemove;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final picked = bytes;
    final stored = url;
    final has = picked != null || stored != null;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(l10n.coverLabel, style: AppTypography.labelLg),
        SizedBox(height: tokens.spaceSm),
        if (has)
          ClipRRect(
            key: const Key('cover-preview'),
            borderRadius: BorderRadius.circular(tokens.radiusMd),
            child: picked != null
                ? Image.memory(
                    picked,
                    height: kCoverHeight,
                    width: double.infinity,
                    fit: BoxFit.cover,
                    cacheWidth: 1080,
                    errorBuilder: (context, error, stackTrace) => SizedBox(
                      height: kCoverHeight,
                      child: _coverPlaceholder(context),
                    ),
                  )
                : CoverImage(url: stored!),
          ),
        Wrap(
          spacing: tokens.spaceSm,
          children: [
            TextButton.icon(
              key: const Key('pick-cover'),
              onPressed: onPick,
              icon: const Icon(AppIcons.gallery),
              label: Text(has ? l10n.changeCover : l10n.addCover),
            ),
            if (has)
              TextButton.icon(
                key: const Key('remove-cover'),
                onPressed: onRemove,
                icon: const Icon(AppIcons.close),
                label: Text(l10n.removeCover),
              ),
          ],
        ),
      ],
    );
  }
}

/// The first attendees as overlapping round pictures.
class AvatarStack extends ConsumerWidget {
  const AvatarStack({required this.people, super.key});

  final List<AttendeePreview> people;

  static const int _max = 4;
  static const double _size = 28;
  static const double _step = 20;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final scheme = Theme.of(context).colorScheme;
    final shown = people.take(_max).toList();
    if (shown.isEmpty) return const SizedBox.shrink();
    return ExcludeSemantics(
      child: SizedBox(
        width: _size + (shown.length - 1) * _step,
        height: _size,
        child: Stack(
          children: [
            for (final (index, person) in shown.indexed)
              PositionedDirectional(
                start: index * _step,
                child: Container(
                  key: Key('preview-${person.personId}'),
                  width: _size,
                  height: _size,
                  padding: const EdgeInsets.all(1.5),
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    color: scheme.surfaceContainerLowest,
                  ),
                  child: ClipOval(child: _face(context, ref, person)),
                ),
              ),
          ],
        ),
      ),
    );
  }

  Widget _face(BuildContext context, WidgetRef ref, AttendeePreview person) {
    final scheme = Theme.of(context).colorScheme;
    final name = person.displayName ?? '';
    final initial = ColoredBox(
      color: scheme.primaryContainer,
      child: Center(
        child: name.isEmpty
            ? Icon(
                AppIcons.profile,
                size: 16,
                color: scheme.onPrimaryContainer,
              )
            : Text(
                String.fromCharCode(name.runes.first),
                textScaler: TextScaler.noScaling,
                style: AppTypography.labelSm.copyWith(
                  color: scheme.onPrimaryContainer,
                ),
              ),
      ),
    );
    final url = person.avatarUrl;
    if (url == null) return initial;
    return Image(
      image: ref.watch(avatarImageProvider)(url),
      fit: BoxFit.cover,
      width: double.infinity,
      height: double.infinity,
      frameBuilder: (context, child, frame, _) =>
          frame == null ? initial : child,
      // The error names the URL: it is not shown or logged.
      errorBuilder: (context, error, stackTrace) => initial,
    );
  }
}
