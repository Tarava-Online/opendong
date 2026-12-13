import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:latlong2/latlong.dart';

import '../../config/app_config.dart';
import '../../events/event_logic.dart';
import '../../events/map_cache.dart';
import '../../events/place_search.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';
import '../profile/profile_widgets.dart';
import 'place_search_widgets.dart';
import 'user_location.dart';

/// Tap the map to place the pin, or pick a search result; pops the chosen
/// [MapPoint]. The tile server learns which area is looked at; see
/// [MapTileCache] for what is kept on disk. The user's position only moves the
/// map and draws a dot: it never becomes the pin by itself.
class MapPickerScreen extends ConsumerStatefulWidget {
  const MapPickerScreen({this.initial, super.key});

  final MapPoint? initial;

  @override
  ConsumerState<MapPickerScreen> createState() => _MapPickerScreenState();
}

class _MapPickerScreenState extends ConsumerState<MapPickerScreen> {
  static const double _pinSize = 40;
  static const double _dotSize = 20;

  /// Zoom around a point of interest: the pin, the user or a search result.
  static const double _closeZoom = 15;
  static const double _areaZoom = 13;

  /// Keeps the search results clear of the attribution line.
  static const double _attributionSpace = 32;

  /// Where an event without a point starts: Tehran.
  static const LatLng _start = LatLng(35.6892, 51.389);

  late MapPoint? _point = widget.initial;

  /// Disposed by the tile layer. Failures are silent, so no tile URL is ever
  /// logged.
  late final NetworkTileProvider _tiles;

  final _map = MapController();

  late final UserLocation _location;
  LatLng? _userPosition;
  int _locationRequests = 0;
  bool _locating = false;

  /// Counts what the user did to the map: a position that arrives after one of
  /// these must not move it.
  int _interactions = 0;

  late final PlaceSearch? _search;
  final _query = TextEditingController();
  PlaceSearchState? _results;

  /// Only the newest search may show its answer.
  int _searchRun = 0;

  @override
  void initState() {
    super.initState();
    // Kept for dispose, where `ref` can no longer be used.
    _location = ref.read(userLocationProvider);
    _search = ref.read(placeSearchProvider);
    _tiles = NetworkTileProvider(
      cachingProvider: ref
          .read(mapTileCacheProvider)
          .providerFor(AppConfig.mapTileUrl),
      silenceExceptions: true,
    );
  }

  @override
  void dispose() {
    // Nothing keeps listening for a position once the screen is gone.
    if (_locationRequests > 0) _location.cancel();
    _search?.abandon();
    _query.dispose();
    _map.dispose();
    super.dispose();
  }

  /// A new event point starts at the user, if they allow it; silently if not.
  void _onMapReady() {
    if (widget.initial == null && _interactions == 0) _locate(asked: false);
  }

  /// Moves the map to the user unless they used the map meanwhile. [asked]:
  /// the user pressed the button, so a failure is explained.
  Future<void> _locate({required bool asked}) async {
    final before = _interactions;
    _locationRequests++;
    if (asked) setState(() => _locating = true);
    final result = await _location.current();
    if (!mounted) return;
    _locationRequests--;
    if (asked) setState(() => _locating = false);
    if (result is LocationFound) {
      // An older position only centres the map: the user may have moved since.
      if (!result.older) setState(() => _userPosition = result.position);
      if (_interactions == before) {
        _map.move(result.position, result.older ? _areaZoom : _closeZoom);
        if (asked && result.older) {
          showMessage(context, AppLocalizations.of(context).locationOlder);
        }
      }
      return;
    }
    if (!asked) return;
    final l10n = AppLocalizations.of(context);
    showMessage(context, switch (result) {
      LocationDenied() => l10n.locationDenied,
      LocationDisabled() => l10n.locationDisabled,
      LocationNoProvider() => l10n.locationNoProvider,
      _ => l10n.locationUnavailable,
    });
  }

  Future<void> _runSearch() async {
    final search = _search!;
    final query = cleanPlaceQuery(_query.text);
    if (query.isEmpty) return;
    final language = Localizations.localeOf(context).languageCode;
    final run = ++_searchRun;
    setState(() => _results = const PlaceSearchLoading());
    PlaceSearchState? next;
    try {
      final places = await search.search(query, language: language);
      if (places != null) next = PlaceSearchDone(places);
    } on PlaceSearchException {
      next = const PlaceSearchFailed();
    }
    if (mounted && run == _searchRun && next != null) {
      setState(() => _results = next);
    }
  }

  void _closeSearch() {
    _searchRun++;
    _search?.abandon();
    if (_results != null) setState(() => _results = null);
  }

  void _onTap(LatLng at) {
    _interactions++;
    _closeSearch();
    FocusManager.instance.primaryFocus?.unfocus();
    setState(() => _point = MapPoint(at.latitude, at.longitude));
  }

  void _select(Place place) {
    _interactions++;
    _closeSearch();
    FocusManager.instance.primaryFocus?.unfocus();
    final point = MapPoint(place.latitude, place.longitude);
    setState(() => _point = point);
    _map.move(LatLng(point.latitude, point.longitude), _closeZoom);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    final point = _point;
    final initial = widget.initial;
    final user = _userPosition;
    final results = _results;
    // With the keyboard open the map and the results need the room. Read above
    // the Scaffold, which takes the inset away from its body.
    final typing = MediaQuery.viewInsetsOf(context).bottom > 0;
    return Scaffold(
      appBar: AppBar(title: Text(l10n.mapPickerTitle)),
      body: SafeArea(
        child: Column(
          children: [
            // Hidden with Visibility, never removed: children of other types in
            // the same places would rebuild their neighbours, so the search
            // field would lose its focus (closing the keyboard) and the map its
            // position.
            Visibility(
              visible: !typing,
              child: Padding(
                padding: EdgeInsets.all(tokens.spaceMd),
                child: Text(
                  [
                    l10n.mapPickerHint,
                    if (_search != null) l10n.placeSearchNote,
                  ].join(' '),
                  style: AppTypography.bodySm,
                ),
              ),
            ),
            if (_search != null)
              Padding(
                padding: EdgeInsets.fromLTRB(
                  tokens.spaceMd,
                  typing ? tokens.spaceXs : 0,
                  tokens.spaceMd,
                  tokens.spaceSm,
                ),
                child: TextField(
                  key: const Key('place-search'),
                  controller: _query,
                  textInputAction: TextInputAction.search,
                  inputFormatters: [
                    LengthLimitingTextInputFormatter(kPlaceQueryMaxLength),
                  ],
                  // Only on submit: the geocoder forbids search-as-you-type.
                  onSubmitted: (_) => _runSearch(),
                  onChanged: (text) {
                    if (text.isEmpty) _closeSearch();
                  },
                  decoration: InputDecoration(
                    isDense: true,
                    filled: true,
                    fillColor: scheme.surfaceContainerLow,
                    border: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(tokens.radiusMd),
                      borderSide: BorderSide.none,
                    ),
                    hintText: l10n.placeSearchHint,
                    suffixIcon: IconButton(
                      tooltip: l10n.placeSearchButton,
                      icon: const Icon(AppIcons.search),
                      onPressed: () {
                        FocusManager.instance.primaryFocus?.unfocus();
                        _runSearch();
                      },
                    ),
                  ),
                ),
              ),
            Expanded(
              child: Stack(
                children: [
                  FlutterMap(
                    mapController: _map,
                    options: MapOptions(
                      initialCenter: initial == null
                          ? _start
                          : LatLng(initial.latitude, initial.longitude),
                      initialZoom: initial == null ? 11 : _closeZoom,
                      interactionOptions: const InteractionOptions(
                        flags: InteractiveFlag.all & ~InteractiveFlag.rotate,
                      ),
                      onMapReady: _onMapReady,
                      onPositionChanged: (_, hasGesture) {
                        if (hasGesture) _interactions++;
                      },
                      onTap: (_, at) => _onTap(at),
                    ),
                    children: [
                      TileLayer(
                        urlTemplate: AppConfig.mapTileUrl,
                        userAgentPackageName: 'io.github.opendong.dongino',
                        tileProvider: _tiles,
                      ),
                      if (user != null)
                        MarkerLayer(
                          markers: [
                            Marker(
                              point: user,
                              width: _dotSize,
                              height: _dotSize,
                              child: IgnorePointer(
                                child: Semantics(
                                  label: l10n.myLocationMarker,
                                  child: DecoratedBox(
                                    key: const Key('user-dot'),
                                    decoration: BoxDecoration(
                                      color: scheme.tertiary,
                                      shape: BoxShape.circle,
                                      border: Border.all(
                                        color: scheme.surface,
                                        width: 3,
                                      ),
                                    ),
                                  ),
                                ),
                              ),
                            ),
                          ],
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
                                key: const Key('map-pin'),
                                size: _pinSize,
                                color: scheme.error,
                              ),
                            ),
                          ],
                        ),
                    ],
                  ),
                  // Required by the OpenStreetMap licence; it covers the
                  // search results too.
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
                  if (results == null)
                    PositionedDirectional(
                      bottom: _attributionSpace + tokens.spaceSm,
                      end: tokens.spaceMd,
                      child: FloatingActionButton.small(
                        heroTag: null,
                        tooltip: l10n.myLocationButton,
                        onPressed: _locating
                            ? null
                            : () => _locate(asked: true),
                        child: _locating
                            ? const SizedBox.square(
                                dimension: 20,
                                child: CircularProgressIndicator(
                                  strokeWidth: 2,
                                ),
                              )
                            : const Icon(AppIcons.myLocation),
                      ),
                    )
                  else
                    Positioned(
                      top: 0,
                      left: 0,
                      right: 0,
                      bottom: _attributionSpace,
                      child: PlaceSearchPanel(
                        state: results,
                        onSelected: _select,
                      ),
                    ),
                ],
              ),
            ),
            Visibility(
              visible: !typing,
              child: Padding(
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
            ),
          ],
        ),
      ),
    );
  }
}
