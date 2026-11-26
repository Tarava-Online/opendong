import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:latlong2/latlong.dart';

import '../../config/app_config.dart';
import '../../events/event_logic.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';

/// Tap the map to place the pin; pops the chosen [MapPoint]. The tile server
/// learns which area is looked at; nothing is cached on disk.
class MapPickerScreen extends StatefulWidget {
  const MapPickerScreen({this.initial, super.key});

  final MapPoint? initial;

  @override
  State<MapPickerScreen> createState() => _MapPickerScreenState();
}

class _MapPickerScreenState extends State<MapPickerScreen> {
  static const double _pinSize = 40;

  /// Where an event without a point starts: Tehran.
  static const LatLng _start = LatLng(35.6892, 51.389);

  late MapPoint? _point = widget.initial;

  /// Disposed by the tile layer. No disk cache: the tiles would show where
  /// events take place. Failures are silent, so no tile URL is ever logged.
  final _tiles = NetworkTileProvider(
    cachingProvider: const DisabledMapCachingProvider(),
    silenceExceptions: true,
  );

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final point = _point;
    final initial = widget.initial;
    return Scaffold(
      appBar: AppBar(title: Text(l10n.mapPickerTitle)),
      body: SafeArea(
        child: Column(
          children: [
            Padding(
              padding: EdgeInsets.all(tokens.spaceMd),
              child: Text(l10n.mapPickerHint, style: AppTypography.bodySm),
            ),
            Expanded(
              child: Stack(
                children: [
                  FlutterMap(
                    options: MapOptions(
                      initialCenter: initial == null
                          ? _start
                          : LatLng(initial.latitude, initial.longitude),
                      initialZoom: initial == null ? 11 : 15,
                      interactionOptions: const InteractionOptions(
                        flags: InteractiveFlag.all & ~InteractiveFlag.rotate,
                      ),
                      onTap: (_, at) => setState(
                        () => _point = MapPoint(at.latitude, at.longitude),
                      ),
                    ),
                    children: [
                      TileLayer(
                        urlTemplate: AppConfig.mapTileUrl,
                        userAgentPackageName: 'io.github.opendong.dongino',
                        tileProvider: _tiles,
                      ),
                      if (point != null)
                        MarkerLayer(
                          markers: [
                            Marker(
                              point: LatLng(point.latitude, point.longitude),
                              width: _pinSize,
                              height: _pinSize,
                              // The tip of the pin sits on the point.
                              alignment: Alignment.topCenter,
                              child: Icon(
                                AppIcons.place,
                                size: _pinSize,
                                color: scheme.error,
                              ),
                            ),
                          ],
                        ),
                    ],
                  ),
                  // Required by the OpenStreetMap licence.
                  PositionedDirectional(
                    bottom: 0,
                    end: 0,
                    child: ColoredBox(
                      color: scheme.surface,
                      child: Padding(
                        padding: EdgeInsets.all(tokens.spaceXs),
                        child: Text(
                          l10n.mapAttribution,
                          style: AppTypography.labelSm,
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ),
            Padding(
              padding: EdgeInsets.all(tokens.pageMargin),
              child: SizedBox(
                width: double.infinity,
                child: FilledButton(
                  onPressed: point == null
                      ? null
                      : () => Navigator.of(context).pop(point),
                  child: Text(l10n.useThisPoint),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
