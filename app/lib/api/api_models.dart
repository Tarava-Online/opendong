/// Wire models from `contract/openapi.yaml` (components/schemas).
library;

/// `DeviceInfo`: sent with sign-up, login and recover.
class DeviceInfo {
  const DeviceInfo({
    required this.deviceId,
    required this.name,
    this.platform = 'android',
  });

  final String deviceId;

  /// Human label, 1..64 characters (the phone model).
  final String name;
  final String platform;

  Map<String, Object?> toJson() => {
    'device_id': deviceId,
    'name': name,
    'platform': platform,
  };
}

/// `TokenPair`.
class TokenPair {
  const TokenPair({
    required this.accessToken,
    required this.tokenType,
    required this.expiresIn,
    required this.refreshToken,
    required this.refreshExpiresIn,
  });

  factory TokenPair.fromJson(Map<String, Object?> json) => TokenPair(
    accessToken: json['access_token']! as String,
    tokenType: json['token_type']! as String,
    expiresIn: json['expires_in']! as int,
    refreshToken: json['refresh_token']! as String,
    refreshExpiresIn: json['refresh_expires_in']! as int,
  );

  final String accessToken;
  final String tokenType;
  final int expiresIn;
  final String refreshToken;
  final int refreshExpiresIn;

  // No toJson / toString on purpose: tokens must not leak into logs.
}

/// `Me`.
class Me {
  const Me({
    required this.id,
    required this.phone,
    required this.displayName,
    required this.email,
    required this.pendingEmail,
    required this.avatarUrl,
    required this.paymentCard,
    required this.iban,
    required this.createdAt,
    this.adultConfirmed = false,
  });

  factory Me.fromJson(Map<String, Object?> json) => Me(
    id: json['id']! as String,
    phone: json['phone']! as String,
    displayName: json['display_name']! as String,
    email: json['email'] as String?,
    pendingEmail: json['pending_email'] as String?,
    avatarUrl: json['avatar_url'] as String?,
    paymentCard: json['payment_card'] as String?,
    iban: json['iban'] as String?,
    createdAt: DateTime.parse(json['created_at']! as String),
    adultConfirmed: json['adult_confirmed'] == true,
  );

  final String id;

  /// E.164.
  final String phone;
  final String displayName;

  /// Verified email used for password reset; null until one is verified.
  final String? email;

  /// Address waiting for its code, else null.
  final String? pendingEmail;
  final String? avatarUrl;
  final String? paymentCard;
  final String? iban;
  final DateTime createdAt;

  /// The account said it is of age (`adult_confirmed`); an older server sends
  /// nothing, which is the same as no.
  final bool adultConfirmed;

  Me withoutAvatar() => Me(
    id: id,
    phone: phone,
    displayName: displayName,
    email: email,
    pendingEmail: pendingEmail,
    avatarUrl: null,
    paymentCard: paymentCard,
    iban: iban,
    createdAt: createdAt,
    adultConfirmed: adultConfirmed,
  );
}

/// `Session` (one signed-in device).
class Session {
  const Session({
    required this.id,
    required this.deviceName,
    required this.platform,
    required this.createdAt,
    required this.lastSeenAt,
    required this.current,
  });

  factory Session.fromJson(Map<String, Object?> json) => Session(
    id: json['id']! as String,
    deviceName: json['device_name']! as String,
    platform: json['platform']! as String,
    createdAt: DateTime.parse(json['created_at']! as String),
    lastSeenAt: DateTime.parse(json['last_seen_at']! as String),
    current: json['current']! as bool,
  );

  final String id;
  final String deviceName;
  final String platform;
  final DateTime createdAt;
  final DateTime lastSeenAt;
  final bool current;
}

/// Answer of sign-up, login and recover.
class AuthResult {
  const AuthResult({required this.tokens, required this.user});

  factory AuthResult.fromJson(Map<String, Object?> json) => AuthResult(
    tokens: TokenPair.fromJson(json['tokens']! as Map<String, Object?>),
    user: Me.fromJson(json['user']! as Map<String, Object?>),
  );

  final TokenPair tokens;
  final Me user;
}
