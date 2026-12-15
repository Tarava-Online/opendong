/// The poems of the Hafez fal: a checked edition bundled with the app, plus a
/// short reading of each one. Nothing here needs a network.
library;

import 'dart:convert';

/// One verse: two hemistichs.
typedef FalVerse = ({String first, String second});

class FalPoem {
  const FalPoem({
    required this.id,
    required this.number,
    required this.verses,
    required this.meaning,
  });

  factory FalPoem.fromJson(Map<String, Object?> json) => FalPoem(
    id: json['id']! as String,
    number: json['number']! as int,
    verses: [
      for (final verse in json['verses']! as List)
        (
          first: _oneLine((verse as List)[0] as String),
          second: _oneLine(verse[1] as String),
        ),
    ],
    meaning: json['meaning']! as String,
  );

  final String id;

  /// The number in the edition.
  final int number;
  final List<FalVerse> verses;

  /// Two or three short sentences.
  final String meaning;
}

// A few hemistichs break over two lines in the edition; the screen wraps text
// itself.
String _oneLine(String text) => text.replaceAll('\n', ' ');

/// Reads the bundled file. Throws [FormatException] when it is malformed.
List<FalPoem> parseHafez(String raw) {
  try {
    final data = jsonDecode(raw) as Map<String, Object?>;
    return [
      for (final poem in data['poems']! as List)
        FalPoem.fromJson(Map<String, Object?>.from(poem as Map)),
    ];
  } on TypeError {
    throw const FormatException('malformed hafez.json');
  }
}

/// The text shared or copied: a heading, who it is for, the verses and the
/// reading. [heading] and [forLine] are already worded for the user.
String falShareText({
  required String heading,
  String? forLine,
  required FalPoem poem,
}) {
  final lines = <String>[
    heading,
    ?forLine,
    '',
    for (final verse in poem.verses) ...[verse.first, verse.second, ''],
    poem.meaning,
  ];
  return lines.join('\n');
}
