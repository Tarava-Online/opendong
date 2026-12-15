/// The photos of an event: a tile of the grid, and one photo on the whole
/// screen with the others a swipe away.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/file_models.dart';
import '../../core/jalali_format.dart';
import '../../files/downloads.dart';
import '../../files/photo_store.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../profile/platform_services.dart';
import '../profile/profile_widgets.dart';

/// The photo when it is on the phone, else its tiny blurred preview.
class _Photo extends ConsumerWidget {
  const _Photo({
    required this.eventId,
    required this.file,
    required this.fit,
    required this.width,
  });

  final String eventId;
  final EventFile file;
  final BoxFit fit;

  /// Decoded no wider than this, in pixels.
  final int width;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final scheme = Theme.of(context).colorScheme;
    final path = ref.watch(downloadsProvider.select((s) => s.photos[file.id]));
    final empty = Center(
      child: Icon(AppIcons.gallery, color: scheme.onSurfaceVariant),
    );
    final bytes = file.preview;
    final preview = bytes == null
        ? empty
        : Image.memory(
            bytes,
            fit: fit,
            width: double.infinity,
            height: double.infinity,
            gaplessPlayback: true,
            excludeFromSemantics: true,
            errorBuilder: (_, _, _) => empty,
          );
    if (path == null) return preview;
    return Image(
      key: ValueKey(path),
      image: ResizeImage(
        ref.watch(photoFileImageProvider)(path),
        width: width,
        policy: ResizeImagePolicy.fit,
      ),
      fit: fit,
      width: double.infinity,
      height: double.infinity,
      gaplessPlayback: true,
      excludeFromSemantics: true,
      frameBuilder: (_, child, frame, _) => frame == null ? preview : child,
      errorBuilder: (_, _, _) {
        // Damaged, or a kind this phone cannot draw: offered for download.
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (!context.mounted) return;
          ref.read(downloadsProvider.notifier).forgetPhoto(eventId, file.id);
        });
        return preview;
      },
    );
  }
}

/// What lies over a photo that is not on the phone: the way to get it.
class _DownloadMark extends ConsumerWidget {
  const _DownloadMark({required this.file});

  final EventFile file;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final download = ref.watch(
      downloadsProvider.select((s) => s.active[file.id]),
    );
    final there = ref.watch(
      downloadsProvider.select((s) => s.photos.containsKey(file.id)),
    );
    if (there) return const SizedBox.shrink();
    final running = download != null && !download.failed;
    return Center(
      child: DecoratedBox(
        decoration: const BoxDecoration(
          color: Colors.black54,
          shape: BoxShape.circle,
        ),
        child: SizedBox.square(
          dimension: 44,
          child: Stack(
            alignment: Alignment.center,
            children: [
              if (running)
                Positioned.fill(
                  child: Padding(
                    padding: const EdgeInsets.all(3),
                    child: CircularProgressIndicator(
                      // Turns until the first bytes arrive.
                      value: download.progress == 0 ? null : download.progress,
                      strokeWidth: 3,
                      color: Colors.white,
                    ),
                  ),
                ),
              Icon(
                running
                    ? AppIcons.close
                    : download != null
                    ? AppIcons.warning
                    : AppIcons.download,
                color: Colors.white,
                size: running ? 18 : 24,
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// One photo of the grid. A tap downloads it, or opens it when it is there.
class PhotoTile extends ConsumerWidget {
  const PhotoTile({
    required this.eventId,
    required this.file,
    required this.onDownload,
    required this.onOpen,
    required this.onLongPress,
    super.key,
  });

  final String eventId;
  final EventFile file;
  final VoidCallback onDownload;
  final VoidCallback onOpen;
  final VoidCallback onLongPress;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final there = ref.watch(
      downloadsProvider.select((s) => s.photos.containsKey(file.id)),
    );
    final running = ref.watch(
      downloadsProvider.select((s) => s.active[file.id]?.failed == false),
    );
    final width =
        MediaQuery.sizeOf(context).width *
        MediaQuery.devicePixelRatioOf(context) /
        2;
    return Semantics(
      button: true,
      image: true,
      label: [
        running
            ? l10n.cancelButton
            : there
            ? l10n.filesOpen
            : l10n.filesDownload,
        l10n.filesPhotoOf(file.uploadedByName ?? l10n.deletedMember),
      ].join(' '),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(tokens.radiusMd),
        child: Material(
          color: scheme.surfaceContainerHigh,
          child: Stack(
            fit: StackFit.expand,
            children: [
              _Photo(
                eventId: eventId,
                file: file,
                fit: BoxFit.cover,
                width: width.round(),
              ),
              _DownloadMark(file: file),
              Material(
                type: MaterialType.transparency,
                child: InkWell(
                  onTap: running
                      ? () =>
                            ref.read(downloadsProvider.notifier).cancel(file.id)
                      : there
                      ? onOpen
                      : onDownload,
                  onLongPress: onLongPress,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// [photos] on the whole screen, starting with the one at [initial].
class PhotoViewer extends ConsumerStatefulWidget {
  const PhotoViewer({
    required this.groupId,
    required this.eventId,
    required this.photos,
    required this.initial,
    super.key,
  });

  final String groupId;
  final String eventId;
  final List<EventFile> photos;
  final int initial;

  @override
  ConsumerState<PhotoViewer> createState() => _PhotoViewerState();
}

class _PhotoViewerState extends ConsumerState<PhotoViewer> {
  late final _pages = PageController(initialPage: widget.initial);
  late int _index = widget.initial;

  /// A zoomed photo is moved by the finger, not changed for the next one.
  bool _zoomed = false;
  int _fingers = 0;
  bool _saving = false;

  @override
  void dispose() {
    _pages.dispose();
    super.dispose();
  }

  void _go(int step) => _pages.animateToPage(
    _index + step,
    duration: const Duration(milliseconds: 250),
    curve: Curves.easeOut,
  );

  void _touch(int change) {
    final before = _fingers;
    _fingers = (_fingers + change).clamp(0, 10);
    if ((before > 1) != (_fingers > 1)) setState(() {});
  }

  Future<void> _save(EventFile file) async {
    final l10n = AppLocalizations.of(context);
    setState(() => _saving = true);
    final outcome = await ref.read(downloadsProvider.notifier).savePhoto(file);
    if (!mounted) return;
    setState(() => _saving = false);
    showMessage(context, switch (outcome) {
      TapOutcome.saved => l10n.filesPhotoSaved,
      TapOutcome.permissionDenied => l10n.filesPermissionDenied,
      _ => l10n.filesSaveFailed,
    });
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final photos = widget.photos;
    final file = photos[_index];
    final there = ref.watch(
      downloadsProvider.select((s) => s.photos.containsKey(file.id)),
    );
    final size = MediaQuery.sizeOf(context);
    // Sharp when zoomed in, without holding a whole camera picture in memory.
    final width = (size.width * MediaQuery.devicePixelRatioOf(context) * 2)
        .clamp(1080, 2560)
        .round();
    return ScreenshotsAllowed(
      child: Scaffold(
        backgroundColor: Colors.black,
        appBar: AppBar(
          backgroundColor: Colors.black,
          foregroundColor: Colors.white,
          title: Text(
            l10n.filesPhotoNumber(
              localDigits(l10n, '${_index + 1}'),
              localDigits(l10n, '${photos.length}'),
            ),
            style: AppTypography.titleMd.copyWith(color: Colors.white),
          ),
          actions: [
            if (there)
              TextButton.icon(
                key: const Key('save-photo'),
                style: TextButton.styleFrom(foregroundColor: Colors.white),
                onPressed: _saving ? null : () => _save(file),
                icon: const Icon(AppIcons.download),
                label: Text(l10n.filesSaveToPhone),
              ),
          ],
        ),
        body: SafeArea(
          child: Stack(
            children: [
              Listener(
                onPointerDown: (_) => _touch(1),
                onPointerUp: (_) => _touch(-1),
                onPointerCancel: (_) => _touch(-1),
                child: PageView.builder(
                  key: const Key('photo-pages'),
                  controller: _pages,
                  physics: _zoomed || _fingers > 1
                      ? const NeverScrollableScrollPhysics()
                      : null,
                  itemCount: photos.length,
                  onPageChanged: (index) => setState(() {
                    _index = index;
                    _zoomed = false;
                  }),
                  itemBuilder: (context, index) => _ViewerPage(
                    key: ValueKey(photos[index].id),
                    groupId: widget.groupId,
                    eventId: widget.eventId,
                    file: photos[index],
                    width: width,
                    onZoomed: (zoomed) {
                      if (index == _index && zoomed != _zoomed) {
                        setState(() => _zoomed = zoomed);
                      }
                    },
                  ),
                ),
              ),
              if (!_zoomed)
                Positioned(
                  left: tokens.spaceSm,
                  right: tokens.spaceSm,
                  bottom: tokens.spaceSm,
                  child: Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      IconButton.filled(
                        key: const Key('previous-photo'),
                        style: _arrow,
                        tooltip: l10n.filesPreviousPhoto,
                        onPressed: _index == 0 ? null : () => _go(-1),
                        icon: const Icon(AppIcons.previous),
                      ),
                      IconButton.filled(
                        key: const Key('next-photo'),
                        style: _arrow,
                        tooltip: l10n.filesNextPhoto,
                        onPressed: _index == photos.length - 1
                            ? null
                            : () => _go(1),
                        icon: const Icon(AppIcons.next),
                      ),
                    ],
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }

  static final _arrow = IconButton.styleFrom(
    backgroundColor: Colors.black54,
    foregroundColor: Colors.white,
    disabledBackgroundColor: Colors.transparent,
    disabledForegroundColor: Colors.transparent,
  );
}

class _ViewerPage extends ConsumerStatefulWidget {
  const _ViewerPage({
    required this.groupId,
    required this.eventId,
    required this.file,
    required this.width,
    required this.onZoomed,
    super.key,
  });

  final String groupId;
  final String eventId;
  final EventFile file;
  final int width;
  final ValueChanged<bool> onZoomed;

  @override
  ConsumerState<_ViewerPage> createState() => _ViewerPageState();
}

class _ViewerPageState extends ConsumerState<_ViewerPage> {
  final _view = TransformationController();
  Offset _at = Offset.zero;

  @override
  void initState() {
    super.initState();
    _view.addListener(_report);
  }

  @override
  void dispose() {
    _view.dispose();
    super.dispose();
  }

  void _report() => widget.onZoomed(_view.value.getMaxScaleOnAxis() > 1.01);

  void _doubleTap() {
    if (_view.value.getMaxScaleOnAxis() > 1.01) {
      _view.value = Matrix4.identity();
      return;
    }
    const scale = 2.5;
    // The touched point stays under the finger.
    _view.value = Matrix4.identity()
      ..translateByDouble(
        -_at.dx * (scale - 1),
        -_at.dy * (scale - 1),
        0,
        1,
      )
      ..scaleByDouble(scale, scale, 1, 1);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final file = widget.file;
    final there = ref.watch(
      downloadsProvider.select((s) => s.photos.containsKey(file.id)),
    );
    final download = ref.watch(
      downloadsProvider.select((s) => s.active[file.id]),
    );
    final photo = _Photo(
      eventId: widget.eventId,
      file: file,
      fit: BoxFit.contain,
      width: widget.width,
    );
    final name = file.uploadedByName ?? l10n.deletedMember;
    if (there) {
      return Semantics(
        image: true,
        label: l10n.filesPhotoOf(name),
        child: GestureDetector(
          onDoubleTapDown: (details) => _at = details.localPosition,
          onDoubleTap: _doubleTap,
          child: InteractiveViewer(
            transformationController: _view,
            maxScale: 5,
            child: photo,
          ),
        ),
      );
    }
    final running = download != null && !download.failed;
    final downloads = ref.read(downloadsProvider.notifier);
    return Semantics(
      button: true,
      label: running ? l10n.cancelButton : l10n.filesDownload,
      child: GestureDetector(
        key: Key('viewer-download-${file.id}'),
        behavior: HitTestBehavior.opaque,
        onTap: () => running
            ? downloads.cancel(file.id)
            : downloads.fetchPhoto(widget.groupId, widget.eventId, file),
        child: Stack(
          fit: StackFit.expand,
          children: [photo, _DownloadMark(file: file)],
        ),
      ),
    );
  }
}
