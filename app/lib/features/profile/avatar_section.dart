import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../api/api_models.dart';
import '../../auth/auth_providers.dart';
import '../../expenses/receipt_services.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import 'avatar_crop_screen.dart';
import 'avatar_image.dart';
import 'platform_services.dart';
import 'profile_widgets.dart';

/// Largest photo the server accepts (`too_large` above it).
const int kMaxAvatarBytes = 5 * 1024 * 1024;

const double _avatarSize = 96;

/// The profile photo with "change" and "remove".
class AvatarSection extends ConsumerStatefulWidget {
  const AvatarSection({required this.user, super.key});

  final Me user;

  @override
  ConsumerState<AvatarSection> createState() => _AvatarSectionState();
}

class _AvatarSectionState extends ConsumerState<AvatarSection> {
  bool _busy = false;

  AuthController get _auth => ref.read(authControllerProvider.notifier);

  Future<void> _change() async {
    final l10n = AppLocalizations.of(context);
    final source = await showModalBottomSheet<PhotoSource>(
      context: context,
      useRootNavigator: true,
      builder: (context) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            ListTile(
              leading: const Icon(AppIcons.gallery),
              title: Text(l10n.chooseFromGallery),
              onTap: () => Navigator.of(context).pop(PhotoSource.gallery),
            ),
            ListTile(
              leading: const Icon(AppIcons.camera),
              title: Text(l10n.takePhoto),
              onTap: () => Navigator.of(context).pop(PhotoSource.camera),
            ),
          ],
        ),
      ),
    );
    if (source == null || !mounted) return;
    await _run(() => _upload(source));
  }

  /// Picks a photo, lets the user crop it and uploads the cropped square.
  Future<void> _upload(PhotoSource source) async {
    final auth = _auth;
    final decode = ref.read(decodeAvatarProvider);
    final bytes = await _pick(source);
    if (bytes == null) return;
    final image = await decode(bytes);
    if (!mounted) {
      image.dispose();
      return;
    }
    // The crop screen owns the image from here on.
    final cropped = await Navigator.of(context, rootNavigator: true)
        .push<Uint8List>(
          MaterialPageRoute(builder: (_) => AvatarCropScreen(image: image)),
        );
    if (cropped == null || !mounted) return;
    if (cropped.length > kMaxAvatarBytes) {
      throw const ApiException(ApiErrorCode.tooLarge);
    }
    await auth.uploadAvatar(cropped);
  }

  /// The picked photo in memory, or null when the user cancelled. The picker's
  /// files are deleted here, before anything else can go wrong.
  Future<Uint8List?> _pick(PhotoSource source) async {
    final discard = ref.read(discardReceiptFilesProvider);
    final photo = await ref.read(pickPhotoProvider)(source);
    if (photo == null) return null;
    try {
      if (await photo.length() > kMaxAvatarBytes) {
        throw const ApiException(ApiErrorCode.tooLarge);
      }
      return await photo.readAsBytes();
    } finally {
      await discard(photo);
    }
  }

  Future<void> _remove() async {
    final l10n = AppLocalizations.of(context);
    final confirmed = await confirmDialog(
      context,
      title: l10n.removePhotoQuestion,
      confirmLabel: l10n.removePhoto,
    );
    if (confirmed && mounted) await _run(_auth.removeAvatar);
  }

  /// One photo operation at a time, with its failure shown to the user.
  Future<void> _run(Future<void> Function() action) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      await action();
    } on ApiException catch (e) {
      if (mounted) showApiError(context, e);
    } on Exception {
      // No camera app, or the photo could not be read.
      if (mounted) {
        showMessage(context, AppLocalizations.of(context).photoPickFailed);
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    return Column(
      children: [
        Stack(
          alignment: Alignment.center,
          children: [
            AvatarImage(url: widget.user.avatarUrl),
            if (_busy) const CircularProgressIndicator(),
          ],
        ),
        SizedBox(height: tokens.spaceSm),
        Wrap(
          alignment: WrapAlignment.center,
          spacing: tokens.spaceSm,
          children: [
            TextButton(
              onPressed: _busy ? null : _change,
              child: Text(l10n.changePhoto),
            ),
            if (widget.user.avatarUrl != null)
              TextButton(
                onPressed: _busy ? null : _remove,
                child: Text(l10n.removePhoto),
              ),
          ],
        ),
      ],
    );
  }
}

/// The round photo behind a presigned URL, which is valid for a few minutes
/// only: when it fails to load, the profile is fetched again for a new one.
class AvatarImage extends ConsumerStatefulWidget {
  const AvatarImage({required this.url, super.key});

  final String? url;

  @override
  ConsumerState<AvatarImage> createState() => _AvatarImageState();
}

class _AvatarImageState extends ConsumerState<AvatarImage> {
  /// One re-fetch per failure streak: if the new URL fails too (object store
  /// down), asking again would loop.
  bool _refetched = false;

  void _onLoadError() {
    if (_refetched) return;
    _refetched = true;
    // Called while building: change state afterwards.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) ref.read(authControllerProvider.notifier).refreshProfile();
    });
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final url = widget.url;
    final placeholder = ColoredBox(
      color: scheme.surfaceContainerHigh,
      child: Icon(
        AppIcons.profile,
        size: _avatarSize / 2,
        color: scheme.onSurfaceVariant,
      ),
    );
    return Semantics(
      image: true,
      label: AppLocalizations.of(context).avatarLabel,
      child: ClipOval(
        child: SizedBox.square(
          dimension: _avatarSize,
          child: url == null
              ? placeholder
              : Image(
                  key: ValueKey(url),
                  image: ref.watch(avatarImageProvider)(url),
                  fit: BoxFit.cover,
                  frameBuilder: (context, child, frame, _) {
                    if (frame == null) return placeholder;
                    _refetched = false;
                    return child;
                  },
                  errorBuilder: (context, error, stackTrace) {
                    // The error names the URL: it is not shown or logged.
                    _onLoadError();
                    return placeholder;
                  },
                ),
        ),
      ),
    );
  }
}
