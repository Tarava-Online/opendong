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
    this.summary,
    this.coupletMeanings,
    this.coupletsByAi,
    this.summaryByAi = true,
    this.sourceUrl,
  });

  factory FalPoem.fromJson(Map<String, Object?> json) {
    final verses = [
      for (final verse in json['verses']! as List)
        (
          first: _oneLine((verse as List)[0] as String),
          second: _oneLine(verse[1] as String),
        ),
    ];
    final couplets = json['couplets'];
    List<String>? meanings;
    List<bool>? byAi;
    if (couplets is List && couplets.length == verses.length) {
      meanings = [for (final c in couplets) (c as String?) ?? ''];
      final by = json['couplets_by'];
      byAi = [
        for (var i = 0; i < meanings.length; i++)
          by is List && by.length == meanings.length ? by[i] == 'ai' : true,
      ];
    }
    final summary = (json['summary'] as String?)?.trim();
    final url = json['source_url'] as String?;
    return FalPoem(
      id: json['id']! as String,
      number: json['number']! as int,
      verses: verses,
      meaning: json['meaning']! as String,
      summary: summary == null || summary.isEmpty ? null : summary,
      coupletMeanings: meanings,
      coupletsByAi: byAi,
      // Unknown or missing: the cautious reading, the caption says "AI".
      summaryByAi: json['summary_by'] != 'users',
      sourceUrl: url == null || url.isEmpty ? null : url,
    );
  }

  final String id;

  /// The number in the edition.
  final int number;
  final List<FalVerse> verses;

  /// Two or three short sentences.
  final String meaning;

  /// Ganjoor's meaning of the whole ghazal; null when the file has none.
  final String? summary;

  /// True when [summary] was written by an AI, false when by Ganjoor users.
  final bool summaryByAi;

  /// One meaning per verse, same length and order as [verses]; null when the
  /// file has none or they did not match.
  final List<String>? coupletMeanings;

  /// Per verse: whether its meaning was written by an AI.
  final List<bool>? coupletsByAi;

  /// The page of the poem on Ganjoor, as a path ("/hafez/ghazal/sh1").
  final String? sourceUrl;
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
