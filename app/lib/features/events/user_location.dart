/// Where the phone is, for the map picker. Android's own location service
/// behind a platform channel (no Google Play services). The position stays in
/// memory: it is not stored, logged or sent to our server.
library;

import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:latlong2/latlong.dart';

sealed class LocationResult {
  const LocationResult();
}

class LocationFound extends LocationResult {
  const LocationFound(this.position);

  final LatLng position;
}

/// The permission was refused.
class LocationDenied extends LocationResult {
  const LocationDenied();
}

/// Location is switched off on the phone.
class LocationDisabled extends LocationResult {
  const LocationDisabled();
}

/// No position in time, or no way to get one.
class LocationUnavailable extends LocationResult {
  const LocationUnavailable();
}

class UserLocation {
  const UserLocation();

  static const MethodChannel channel = MethodChannel('dongino/location');

  /// One position. Asks for the permission when needed; the native side gives
  /// up after a timeout.
  Future<LocationResult> current() async {
    try {
      return parse(await channel.invokeMethod<Object?>('getCurrent'));
    } on PlatformException {
      return const LocationUnavailable();
    } on MissingPluginException {
      return const LocationUnavailable();
    }
  }

  /// Stops a running [current] call, which then answers "unavailable".
  Future<void> cancel() async {
    try {
      await channel.invokeMethod<void>('cancel');
    } on PlatformException {
      // The native timeout ends it.
    } on MissingPluginException {
      // No native side (tests).
    }
  }

  /// The channel's answer; anything unexpected is "unavailable".
  static LocationResult parse(Object? answer) {
    switch (answer) {
      case {
            'status': 'ok',
            'latitude': final double latitude,
            'longitude': final double longitude,
          }
          when latitude.abs() <= 90 && longitude.abs() <= 180:
        return LocationFound(LatLng(latitude, longitude));
      case {'status': 'denied'}:
        return const LocationDenied();
      case {'status': 'disabled'}:
        return const LocationDisabled();
      default:
        return const LocationUnavailable();
    }
  }
}

final userLocationProvider = Provider<UserLocation>(
  (ref) => const UserLocation(),
);
