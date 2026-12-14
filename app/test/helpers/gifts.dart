/// `GroupGiftState` as the server answers it.
Map<String, Object?> giftStateJson({
  bool canRedeem = false,
  Map<String, Object?>? gift,
}) => {'can_redeem': canRedeem, 'gift': gift};

Map<String, Object?> giftJson({
  bool active = true,
  int max = 20,
  int used = 3,
  int bytesUsed = 1000,
}) => {
  'active': active,
  // 2 Bahman 1405.
  'valid_until': '2027-01-22T12:00:00Z',
  'photos_max': max,
  'photos_used': used,
  'bytes_max': 31457280,
  'bytes_used': bytesUsed,
};
