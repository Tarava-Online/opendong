/// The device features the event screens need, behind providers so that tests
/// can replace them.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../events/event_logic.dart';
import 'map_picker_screen.dart';

/// Hands a `geo:` URI to a maps app; false when none took it.
typedef OpenUri = Future<bool> Function(Uri uri);

final openMapsProvider = Provider<OpenUri>((ref) {
  return (uri) async {
    try {
      return await launchUrl(uri, mode: LaunchMode.externalApplication);
    } on PlatformException {
      // The error names the place: it is not shown or logged.
      return false;
    }
  };
});

/// Lets the user put a pin on a map; null when they backed out.
typedef PickMapPoint =
    Future<MapPoint?> Function(BuildContext context, MapPoint? initial);

final pickMapPointProvider = Provider<PickMapPoint>((ref) {
  return (context, initial) =>
      Navigator.of(context, rootNavigator: true).push<MapPoint>(
        MaterialPageRoute(
          builder: (context) => MapPickerScreen(initial: initial),
        ),
      );
});

/// The clock, for "today" in the date picker.
final todayProvider = Provider<DateTime Function()>((ref) => tehranToday);
