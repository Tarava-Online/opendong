import 'package:flutter/material.dart';

import '../../events/place_search.dart';
import '../../l10n/gen/app_localizations.dart';
import '../../theme/app_icons.dart';
import '../../theme/app_tokens.dart';
import '../../theme/app_typography.dart';

sealed class PlaceSearchState {
  const PlaceSearchState();
}

class PlaceSearchLoading extends PlaceSearchState {
  const PlaceSearchLoading();
}

class PlaceSearchDone extends PlaceSearchState {
  const PlaceSearchDone(this.places);

  final List<Place> places;
}

class PlaceSearchFailed extends PlaceSearchState {
  const PlaceSearchFailed();
}

/// The results over the top of the map: as tall as they need to be, and
/// scrollable when the room is smaller than that.
class PlaceSearchPanel extends StatelessWidget {
  const PlaceSearchPanel({
    required this.state,
    required this.onSelected,
    super.key,
  });

  final PlaceSearchState state;
  final ValueChanged<Place> onSelected;

  @override
  Widget build(BuildContext context) {
    final l10n = AppLocalizations.of(context);
    final scheme = Theme.of(context).colorScheme;
    final tokens = Theme.of(context).extension<AppTokens>()!;
    Widget message(String text, {Color? color}) => Padding(
      padding: EdgeInsets.all(tokens.spaceLg),
      child: Text(
        text,
        textAlign: TextAlign.center,
        style: AppTypography.bodyMd.copyWith(color: color),
      ),
    );
    return Align(
      alignment: Alignment.topCenter,
      child: Material(
        color: scheme.surfaceContainerLowest,
        elevation: 2,
        child: SizedBox(
          width: double.infinity,
          child: SingleChildScrollView(
            child: Semantics(
              liveRegion: true,
              child: switch (state) {
                PlaceSearchLoading() => Padding(
                  padding: EdgeInsets.all(tokens.spaceLg),
                  child: const Center(child: CircularProgressIndicator()),
                ),
                PlaceSearchFailed() => message(
                  l10n.placeSearchFailed,
                  color: scheme.error,
                ),
                PlaceSearchDone(:final places) when places.isEmpty => message(
                  l10n.placeSearchEmpty,
                ),
                PlaceSearchDone(:final places) => Column(
                  children: [
                    for (final (index, place) in places.indexed)
                      ListTile(
                        key: Key('place-$index'),
                        leading: const Icon(AppIcons.place),
                        title: Text(
                          place.name,
                          maxLines: 3,
                          overflow: TextOverflow.ellipsis,
                        ),
                        onTap: () => onSelected(place),
                      ),
                  ],
                ),
              },
            ),
          ),
        ),
      ),
    );
  }
}
