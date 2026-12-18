/// The adult fal (Iraj Mirza): one poem from `GET /groups/{id}/games/fal/iraj`.
/// It is held in memory for the screen that shows it and never written to
/// disk.
library;

/// How a line of the poem sits on the page (`positions`).
abstract final class IrajPos {
  /// The first hemistich of a couplet.
  static const first = 0;

  /// The second hemistich of a couplet.
  static const second = 1;

  /// A centred line (positions 2 and 3).
  static bool centred(int p) => p == 2 || p == 3;
}

enum IrajBlockKind { couplet, centred, paragraph }

/// One block of the page: a couplet, a centred line or a paragraph.
class IrajBlock {
  const IrajBlock(this.kind, this.first, [this.second]);

  final IrajBlockKind kind;
  final String first;
  final String? second;
}

class IrajPoem {
  const IrajPoem({
    required this.id,
    required this.title,
    required this.form,
    required this.sourceUrl,
    required this.lines,
    required this.positions,
    required this.summary,
  });

  factory IrajPoem.fromJson(Map<String, Object?> json) {
    final rawLines = json['lines'];
    final lines = [
      if (rawLines is List)
        for (final l in rawLines)
          if (l is String) l,
    ];
    final raw = json['positions'] is List
        ? json['positions']! as List
        : const <Object?>[];
    final summary = json['summary'] is String
        ? (json['summary']! as String).trim()
        : null;
    final url = json['source_url'] is String
        ? json['source_url']! as String
        : null;
    return IrajPoem(
      id: '${json['id'] ?? ''}',
      title: json['title'] is String ? json['title']! as String : '',
      form: json['form'] is String ? json['form']! as String : '',
      sourceUrl: url == null || url.isEmpty ? null : url,
      lines: lines,
      // A missing or short list reads as paragraphs (-1).
      positions: [
        for (var i = 0; i < lines.length; i++)
          i < raw.length && raw[i] is num ? (raw[i]! as num).toInt() : -1,
      ],
      summary: summary == null || summary.isEmpty ? null : summary,
    );
  }

  final String id;
  final String title;
  final String form;

  /// A path on the poetry site, when the server gives one.
  final String? sourceUrl;
  final List<String> lines;
  final List<int> positions;
  final String? summary;

  /// The lines as blocks. A first hemistich takes the second one after it.
  List<IrajBlock> get blocks {
    final out = <IrajBlock>[];
    var i = 0;
    while (i < lines.length) {
      final p = positions[i];
      if (p == IrajPos.first) {
        final pair = i + 1 < lines.length && positions[i + 1] == IrajPos.second;
        out.add(
          IrajBlock(IrajBlockKind.couplet, lines[i], pair ? lines[i + 1] : null),
        );
        i += pair ? 2 : 1;
      } else if (p == IrajPos.second) {
        out.add(IrajBlock(IrajBlockKind.couplet, '', lines[i]));
        i++;
      } else if (IrajPos.centred(p)) {
        out.add(IrajBlock(IrajBlockKind.centred, lines[i]));
        i++;
      } else {
        out.add(IrajBlock(IrajBlockKind.paragraph, lines[i]));
        i++;
      }
    }
    return out;
  }
}
