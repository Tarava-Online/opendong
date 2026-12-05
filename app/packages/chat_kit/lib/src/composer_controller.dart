import 'package:flutter/widgets.dart';

import 'controller.dart';
import 'models.dart';
import 'text_offsets.dart';

/// Keeps mention ranges (UTF-16 indexes, as the text field reports them) in
/// step with edits of the text. A range that an edit touches is dropped.
class MentionTracker {
  final List<MentionDraft> _ranges = [];

  List<MentionDraft> get ranges => List.unmodifiable(_ranges);

  void add(MentionDraft d) {
    _ranges
      ..add(d)
      ..sort((a, b) => a.start.compareTo(b.start));
  }

  void clear() => _ranges.clear();

  /// Reconciles the ranges with a change from [oldText] to [newText].
  void update(String oldText, String newText) {
    if (oldText == newText || _ranges.isEmpty) return;
    var p = 0;
    final maxP = oldText.length < newText.length ? oldText.length : newText.length;
    while (p < maxP && oldText.codeUnitAt(p) == newText.codeUnitAt(p)) {
      p++;
    }
    var s = 0;
    while (s < maxP - p &&
        oldText.codeUnitAt(oldText.length - 1 - s) ==
            newText.codeUnitAt(newText.length - 1 - s)) {
      s++;
    }
    final removedEnd = oldText.length - s;
    final delta = (newText.length - s) - removedEnd;
    final next = <MentionDraft>[];
    for (final r in _ranges) {
      if (r.end <= p) {
        next.add(r);
      } else if (r.start >= removedEnd) {
        next.add(MentionDraft(
            userId: r.userId, start: r.start + delta, end: r.end + delta));
      } // else: overlaps the edit, dropped.
    }
    _ranges
      ..clear()
      ..addAll(next);
  }
}

/// State of the composer: text, mentions, reply and edit target, picker query.
class ChatComposerController extends ChangeNotifier {
  ChatComposerController() {
    text.addListener(_onText);
  }

  final TextEditingController text = TextEditingController();
  final FocusNode focusNode = FocusNode();
  final MentionTracker _tracker = MentionTracker();
  String _last = '';
  ChatMessage? _replyTo;
  ChatMessage? _editing;

  ChatMessage? get replyTo => _replyTo;
  ChatMessage? get editing => _editing;
  List<MentionDraft> get mentions => _tracker.ranges;

  void _onText() {
    _tracker.update(_last, text.text);
    _last = text.text;
    notifyListeners();
  }

  void startReply(ChatMessage m) {
    _replyTo = m;
    _editing = null;
    notifyListeners();
    focusNode.requestFocus();
  }

  /// Loads [m] into the field. Mentions of the stored body are restored.
  void startEdit(ChatMessage m) {
    _editing = m;
    _replyTo = null;
    final body = m.body ?? '';
    _tracker.clear();
    _last = body;
    text.value = TextEditingValue(
        text: body, selection: TextSelection.collapsed(offset: body.length));
    for (final x in m.mentions) {
      final id = x.userId;
      if (id == null) continue;
      _tracker.add(MentionDraft(
        userId: id,
        start: TextOffsets.toUtf16(body, x.offset),
        end: TextOffsets.toUtf16(body, x.offset + x.length),
      ));
    }
    notifyListeners();
    focusNode.requestFocus();
  }

  void cancelContext() {
    final wasEditing = _editing != null;
    _replyTo = null;
    _editing = null;
    if (wasEditing) clear();
    notifyListeners();
  }

  void clear() {
    _tracker.clear();
    _last = '';
    text.clear();
    _replyTo = null;
    _editing = null;
    notifyListeners();
  }

  /// The text after an `@` that the caret is in, or null.
  String? get mentionQuery => _query()?.$2;

  (int, String)? _query() {
    final sel = text.selection;
    final t = text.text;
    if (!sel.isValid || !sel.isCollapsed) return null;
    final caret = sel.baseOffset;
    if (caret < 1 || caret > t.length) return null;
    var i = caret - 1;
    while (i >= 0) {
      final c = t[i];
      if (c == '@') {
        if (i == 0 || RegExp(r'\s').hasMatch(t[i - 1])) {
          return (i, t.substring(i + 1, caret));
        }
        return null;
      }
      if (RegExp(r'\s').hasMatch(c)) return null;
      i--;
    }
    return null;
  }

  /// Replaces `@query` by `@name ` and records the range.
  void insertMention(ChatMember member) {
    final q = _query();
    if (q == null) return;
    final at = q.$1;
    final caret = text.selection.baseOffset;
    final inserted = '@${member.name} ';
    final newText = text.text.replaceRange(at, caret, inserted);
    _tracker.update(_last, newText); // drops ranges the replaced part touched
    _last = newText;
    final end = at + 1 + member.name.length;
    final len = TextOffsets.length(member.name) + 1;
    text.value = TextEditingValue(
        text: newText,
        selection: TextSelection.collapsed(offset: at + inserted.length));
    if (len <= 65) {
      _tracker.add(MentionDraft(userId: member.userId, start: at, end: end));
    }
    notifyListeners();
  }

  @override
  void dispose() {
    text.removeListener(_onText);
    text.dispose();
    focusNode.dispose();
    super.dispose();
  }
}
