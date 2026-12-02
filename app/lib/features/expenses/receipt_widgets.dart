import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../expenses/receipt_services.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../profile/platform_services.dart';

const double _thumbSize = 96;

/// Asks for a new URL when one stopped working; null when it could not be
/// fetched.
typedef RenewReceiptUrl = Future<String?> Function();

/// Asks whether a receipt photo comes from the gallery or the camera.
Future<PhotoSource?> choosePhotoSource(BuildContext context) {
  final l10n = AppLocalizations.of(context);
  return showModalBottomSheet<PhotoSource>(
    context: context,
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
}

/// A receipt behind a presigned URL. When it fails to load, [onExpired] is
/// asked once for a new one.
class ReceiptImage extends ConsumerStatefulWidget {
  const ReceiptImage({
    required this.url,
    required this.onExpired,
    this.fit = BoxFit.cover,
    super.key,
  });

  final String url;
  final VoidCallback onExpired;
  final BoxFit fit;

  @override
  ConsumerState<ReceiptImage> createState() => _ReceiptImageState();
}

class _ReceiptImageState extends ConsumerState<ReceiptImage> {
  /// One re-fetch per failure streak, so a broken object store cannot loop.
  bool _asked = false;

  void _onLoadError() {
    if (_asked) return;
    _asked = true;
    // Called while building: change state afterwards.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) widget.onExpired();
    });
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final placeholder = ColoredBox(
      color: scheme.surfaceContainerHigh,
      child: Center(
        child: Icon(AppIcons.gallery, color: scheme.onSurfaceVariant),
      ),
    );
    return Image(
      key: ValueKey(widget.url),
      image: ref.watch(receiptImageProvider)(widget.url),
      fit: widget.fit,
      frameBuilder: (context, child, frame, _) {
        if (frame == null) return placeholder;
        _asked = false;
        return child;
      },
      errorBuilder: (context, error, stackTrace) {
        // The error names the URL: it is not shown or logged.
        _onLoadError();
        return placeholder;
      },
    );
  }
}

/// A square preview with an optional remove button.
class ReceiptThumb extends StatelessWidget {
  const ReceiptThumb({
    required this.label,
    required this.child,
    this.onTap,
    this.onRemove,
    super.key,
  });

  /// A new photo that has not been uploaded yet.
  ReceiptThumb.memory({
    required Uint8List bytes,
    required this.label,
    this.onRemove,
    super.key,
  }) : onTap = null,
       child = Image.memory(
         bytes,
         fit: BoxFit.cover,
         cacheWidth: 300,
         errorBuilder: (context, error, stackTrace) =>
             const Icon(AppIcons.gallery),
       );

  final String label;
  final Widget child;
  final VoidCallback? onTap;
  final VoidCallback? onRemove;

  @override
  Widget build(BuildContext context) {
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final remove = onRemove;
    return SizedBox.square(
      dimension: _thumbSize,
      child: Stack(
        fit: StackFit.expand,
        children: [
          Semantics(
            image: true,
            button: onTap != null,
            label: label,
            child: GestureDetector(
              onTap: onTap,
              child: ClipRRect(
                borderRadius: BorderRadius.circular(tokens.radiusMd),
                child: child,
              ),
            ),
          ),
          if (remove != null)
            PositionedDirectional(
              top: 0,
              end: 0,
              child: IconButton.filledTonal(
                tooltip: AppLocalizations.of(context).removeReceipt(label),
                visualDensity: VisualDensity.compact,
                iconSize: 18,
                onPressed: remove,
                icon: const Icon(AppIcons.close),
              ),
            ),
        ],
      ),
    );
  }
}

/// One receipt over the whole screen, with pinch to zoom.
class ReceiptViewerScreen extends ConsumerStatefulWidget {
  const ReceiptViewerScreen({
    required this.url,
    required this.renew,
    this.caption,
    super.key,
  });

  final String url;
  final RenewReceiptUrl renew;

  /// What the receipt belongs to.
  final String? caption;

  @override
  ConsumerState<ReceiptViewerScreen> createState() =>
      _ReceiptViewerScreenState();
}

class _ReceiptViewerScreenState extends ConsumerState<ReceiptViewerScreen> {
  late String _url = widget.url;

  Future<void> _renew() async {
    final fresh = await widget.renew();
    if (mounted && fresh != null) setState(() => _url = fresh);
  }

  @override
  Widget build(BuildContext context) {
    return SecureScreen(
      child: Scaffold(
        appBar: AppBar(
          leading: const CloseButton(),
          title: Text(
            widget.caption ?? AppLocalizations.of(context).receiptTitle,
          ),
        ),
        body: SafeArea(
          child: InteractiveViewer(
            maxScale: 8,
            child: SizedBox.expand(
              child: ReceiptImage(
                url: _url,
                fit: BoxFit.contain,
                onExpired: _renew,
              ),
            ),
          ),
        ),
      ),
    );
  }
}
