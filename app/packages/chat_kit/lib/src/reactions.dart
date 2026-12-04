/// Reaction set version 1 (ADR-0010): the wire carries the key, never the
/// character. Order is the order of the set.
const List<String> chatReactionKeys = [
  'thumbs_up',
  'thumbs_down',
  'heart',
  'joy',
  'wow',
  'sad',
  'angry',
  'party',
  'pray',
  'clap',
  'fire',
  'check',
];

const Map<String, String> chatReactionEmoji = {
  'thumbs_up': '\u{1F44D}',
  'thumbs_down': '\u{1F44E}',
  'heart': '❤️',
  'joy': '\u{1F602}',
  'wow': '\u{1F62E}',
  'sad': '\u{1F622}',
  'angry': '\u{1F621}',
  'party': '\u{1F389}',
  'pray': '\u{1F64F}',
  'clap': '\u{1F44F}',
  'fire': '\u{1F525}',
  'check': '✅',
};

bool isKnownReaction(String key) => chatReactionEmoji.containsKey(key);

/// At most this many keys per user and message (409 `limit_reached`).
const int chatMaxReactionsPerUser = 3;
