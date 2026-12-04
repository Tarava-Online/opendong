import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../api/api_error.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_tokens.dart';
import 'avatar_crop_geometry.dart';
import 'avatar_image.dart';
import 'profile_widgets.dart';

/// Drag and pinch the photo under a square window with a round mask. Pops with
/// the encoded square on "confirm", with null otherwise.
class AvatarCropScreen extends ConsumerStatefulWidget {
  const AvatarCropScreen({required this.image, super.key});

  /// The upright photo. This screen disposes it: it is still painted while the
  /// screen animates out, after the caller has its result.
  final ui.Image image;

  @override
  ConsumerState<AvatarCropScreen> createState() => _AvatarCropScreenState();
}

class _AvatarCropScreenState extends ConsumerState<AvatarCropScreen> {
  late final Size _size = Size(
    widget.image.width.toDouble(),
    widget.image.height.toDouble(),
  );
  late CropView _view = initialCropView(_size);

  /// Where the running gesture began.
  CropView? _startView;
  Offset _startFocal = Offset.zero;
  bool _rendering = false;

  @override
  void dispose() {
    widget.image.dispose();
    super.dispose();
  }

  Future<void> _confirm() async {
    if (_rendering) return;
    setState(() => _rendering = true);
    try {
      final bytes = await ref.read(renderAvatarProvider)(
        widget.image,
        cropSourceRect(_size, _view),
      );
      // "Back" while encoding: the screen is leaving and nothing is uploaded.
      if (!mounted || !(ModalRoute.of(context)?.isCurrent ?? false)) return;
      Navigator.of(context).pop(bytes);
    } on Exception catch (e) {
      if (!mounted) return;
      setState(() => _rendering = false);
      if (e is ApiException) {
        showApiError(context, e);
      } else {
        showMessage(context, AppLocalizations.of(context).photoPickFailed);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final scheme = Theme.of(context).colorScheme;
    final maxZoom = maxCropZoom(_size);
    return Scaffold(
      appBar: AppBar(title: Text(l10n.cropPhotoTitle)),
      body: SafeArea(
        child: Column(
          children: [
            Expanded(
              child: LayoutBuilder(
                builder: (context, constraints) {
                  final area = constraints.biggest;
                  final window = math.max(
                    1.0,
                    area.shortestSide - 2 * tokens.spaceLg,
                  );
                  final middle = area.center(Offset.zero);
                  return Semantics(
                    image: true,
                    label: l10n.cropPhotoHint,
                    child: GestureDetector(
                      key: const ValueKey('avatar-crop-area'),
                      behavior: HitTestBehavior.opaque,
                      // Also called again when a finger is added or lifted.
                      onScaleStart: (details) {
                        _startView = _view;
                        _startFocal = details.localFocalPoint - middle;
                      },
                      onScaleUpdate: (details) {
                        final start = _startView;
                        if (start == null || _rendering) return;
                        setState(
                          () => _view = moveCropView(
                            _size,
                            start: start,
                            startFocal: _startFocal,
                            focal: details.localFocalPoint - middle,
                            scale: details.scale,
                            window: window,
                          ),
                        );
                      },
                      child: ClipRect(
                        child: CustomPaint(
                          size: area,
                          painter: _CropPainter(
                            image: widget.image,
                            view: _view,
                            window: window,
                            shade: scheme.surface.withValues(alpha: 0.7),
                            border: scheme.onSurface,
                          ),
                        ),
                      ),
                    ),
                  );
                },
              ),
            ),
            // The zoom without a pinch, also for screen readers.
            MergeSemantics(
              child: Semantics(
                label: l10n.cropZoom,
                child: Slider(
                  value: _view.zoom.clamp(1.0, maxZoom),
                  min: 1,
                  // A slider needs a range, even when it is disabled.
                  max: maxZoom > 1 ? maxZoom : 2,
                  onChanged: maxZoom > 1 && !_rendering
                      ? (zoom) => setState(
                          () => _view = clampCropView(
                            _size,
                            CropView(center: _view.center, zoom: zoom),
                          ),
                        )
                      : null,
                ),
              ),
            ),
            Padding(
              padding: EdgeInsets.all(tokens.pageMargin),
              child: Row(
                children: [
                  Expanded(
                    child: TextButton(
                      onPressed: () => Navigator.of(context).pop(),
                      child: Text(l10n.cancelButton),
                    ),
                  ),
                  SizedBox(width: tokens.spaceSm),
                  Expanded(
                    child: FilledButton(
                      onPressed: _rendering ? null : _confirm,
                      child: Text(l10n.confirmButton),
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _CropPainter extends CustomPainter {
  const _CropPainter({
    required this.image,
    required this.view,
    required this.window,
    required this.shade,
    required this.border,
  });

  final ui.Image image;
  final CropView view;
  final double window;
  final Color shade;
  final Color border;

  @override
  void paint(Canvas canvas, Size size) {
    final source = Size(image.width.toDouble(), image.height.toDouble());
    final frame = Rect.fromCenter(
      center: size.center(Offset.zero),
      width: window,
      height: window,
    );
    final scale = window / cropSide(source, view.zoom);
    final topLeft = frame.center - view.center * scale;
    canvas.drawImageRect(
      image,
      Offset.zero & source,
      topLeft & (source * scale),
      Paint()..filterQuality = FilterQuality.medium,
    );
    // Everything outside the circle is dimmed.
    canvas.drawPath(
      Path()
        ..fillType = PathFillType.evenOdd
        ..addRect(Offset.zero & size)
        ..addOval(frame),
      Paint()..color = shade,
    );
    final line = Paint()
      ..style = PaintingStyle.stroke
      ..color = border;
    canvas
      ..drawRect(frame, line)
      ..drawOval(frame, line);
  }

  @override
  bool shouldRepaint(_CropPainter old) =>
      old.image != image ||
      old.view != view ||
      old.window != window ||
      old.shade != shade ||
      old.border != border;
}
