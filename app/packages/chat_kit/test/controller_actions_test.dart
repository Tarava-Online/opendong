import 'package:chat_kit/chat_kit.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';
import 'support/harness.dart';

void main() {
  group('edit', () {
    test('the 48 h window is read from the clock', () async {
      final h = Harness();
      final mine = msg('m', 2, 5,
          sender: me, createdAt: h.clock.now().subtract(const Duration(hours: 47)));
      final c = await h.open(state(rev: 5, lastSeq: 2), [msg('a', 1, 5), mine]);
      expect(c.canEdit(mine), isTrue);
      h.clock.advance(const Duration(hours: 2));
      expect(c.canEdit(mine), isFalse);
      expect(c.canEdit(msg('o', 1, 1, sender: 'u1')), isFalse, reason: 'not mine');
    });

    test('edit applies the new state and sends mentions in code points',
        () async {
      final h = Harness();
      final mine = msg('m', 1, 5, sender: me, createdAt: h.clock.now());
      final c = await h.open(state(rev: 5, lastSeq: 1), [mine]);
      h.transport.onEdit = (id, body, mentions) async {
        expect(mentions.single.offset, 2);
        return msg('m', 1, 7,
            sender: me, body: body, editedAt: DateTime.utc(2026, 12, 4, 13));
      };
      final f = await c.editMessage('m', '\u{1F389} @Ali hi', mentions: const [
        MentionDraft(userId: 'u2', start: 3, end: 7),
      ]);
      expect(f, isNull);
      expect(c.messages.single.body, '\u{1F389} @Ali hi');
      expect(c.messages.single.editedAt, isNotNull);
    });

    test('a refused edit is returned and published on failures', () async {
      final h = Harness();
      final mine = msg('m', 1, 5, sender: me, createdAt: h.clock.now());
      final c = await h.open(state(rev: 5, lastSeq: 1), [mine]);
      h.transport.onEdit = (id, body, mentions) async => throw const ChatFailure(
          status: 409, code: ChatErrorCode.editWindowClosed);
      final seen = <ChatFailure>[];
      c.failures.listen(seen.add);
      final f = await c.editMessage('m', 'late');
      await settle();
      expect(f!.code, ChatErrorCode.editWindowClosed);
      expect(seen.single.code, ChatErrorCode.editWindowClosed);
      expect(c.messages.single.body, isNot('late'));
    });
  });

  group('delete', () {
    test('for everyone turns the message into a tombstone at once', () async {
      final h = Harness();
      final mine = msg('m', 1, 5, sender: me, body: 'SECRET');
      final c = await h.open(state(rev: 5, lastSeq: 1), [mine]);
      expect(c.canDeleteForEveryone(mine), isTrue);
      h.transport.onDelete = (id) async => msg('m', 1, 8, tombstone: true, sender: me);
      expect(await c.deleteForEveryone('m'), isNull);
      await c.idle;
      expect(c.messages.single.isTombstone, isTrue);
      expect(h.store.debugDump(ref).contains('SECRET'), isFalse);
      expect(h.evictor.ids, ['m']);
    });

    test('a moderator may delete others\' messages, a member may not', () async {
      final other = msg('o', 1, 1, sender: 'u1');
      final mod = await Harness().open(
          state(rev: 5, lastSeq: 1, canModerate: true), [other]);
      expect(mod.canDeleteForEveryone(other), isTrue);
      final member = await Harness().open(state(rev: 5, lastSeq: 1), [other]);
      expect(member.canDeleteForEveryone(other), isFalse);
      expect(member.canDeleteForMe(other), isTrue);
    });

    test('a read-only conversation still allows delete and hide', () async {
      final h = Harness();
      final mine = msg('m', 1, 5, sender: me);
      final c = await h.open(
          state(rev: 5, lastSeq: 1, canPost: false, readOnly: 'cancelled'), [mine]);
      expect(c.canDeleteForEveryone(mine), isTrue);
      expect(c.canEdit(mine), isFalse);
      expect(c.canReact(mine), isFalse);
      expect(c.canReply(mine), isFalse);
    });

    test('for me hides locally, remembers the id and fixes previews', () async {
      final h = Harness();
      final a = msg('a', 1, 1, body: 'SECRET');
      final r = msg('r', 2, 2, replyTo: ReplyPreview.of(a));
      final c = await h.open(state(rev: 5, lastSeq: 2), [a, r]);
      expect(await c.deleteForMe('a'), isNull);
      await c.idle;
      expect(c.messages.map((m) => m.id), ['r']);
      expect(c.messages.single.replyTo!.state, ReplyState.hidden);
      expect(await h.store.hiddenIds(ref), {'a'});
      expect(h.store.debugDump(ref).contains('SECRET'), isFalse);
    });
  });

  group('reactions', () {
    test('adds a reaction and applies the answer', () async {
      final h = Harness();
      final a = msg('a', 1, 1);
      final c = await h.open(state(rev: 5, lastSeq: 1), [a]);
      h.transport.onReaction = (id, key, on) async => msg('a', 1, 6,
          reactions: [Reaction(reaction: key, count: 1, userIds: const [me])]);
      expect(await c.react('a', 'fire', on: true), isNull);
      expect(c.messages.single.reactions.single.reaction, 'fire');
      expect(h.transport.calls, contains('react:a:fire:true'));
    });

    test('the fourth key is refused locally with limit_reached', () async {
      final h = Harness();
      final a = msg('a', 1, 1, reactions: [
        for (final k in ['fire', 'heart', 'joy'])
          Reaction(reaction: k, count: 1, userIds: const [me])
      ]);
      final c = await h.open(state(rev: 5, lastSeq: 1), [a]);
      final f = await c.react('a', 'clap', on: true);
      expect(f!.code, ChatErrorCode.limitReached);
      expect(h.transport.calls.where((x) => x.startsWith('react')), isEmpty);
      // Removing one's own is allowed, and so is repeating a present key.
      h.transport.onReaction = (id, key, on) async => a;
      expect(await c.react('a', 'fire', on: true), isNull);
    });

    test('a key outside the allowlist is refused locally', () async {
      final h = Harness();
      final c = await h.open(state(rev: 5, lastSeq: 1), [msg('a', 1, 1)]);
      final f = await c.react('a', 'shrug', on: true);
      expect(f!.code, ChatErrorCode.invalidReaction);
      expect(h.transport.calls.where((x) => x.startsWith('react')), isEmpty);
    });

    test('no reactions on a tombstone or a deleted account', () async {
      final c = await Harness().open(state(rev: 5, lastSeq: 2), [
        msg('t', 1, 1, tombstone: true),
        msg('d', 2, 2, senderDeleted: true),
      ]);
      expect(c.canReact(c.messages[0]), isFalse);
      expect(c.canReact(c.messages[1]), isFalse);
      expect(c.canReply(c.messages[1]), isFalse);
    });
  });

  group('pin', () {
    test('moderators pin; the state answer sets the pin', () async {
      final h = Harness();
      final a = msg('a', 1, 1);
      final c = await h.open(state(rev: 5, lastSeq: 1, canModerate: true), [a]);
      expect(c.canPinMessage(a), isTrue);
      h.transport.onPin = (id) async => state(rev: 6, lastSeq: 1, pin: pinOf(a));
      expect(await c.setPin('a'), isNull);
      expect(c.pin!.message.id, 'a');
      h.transport.onPin = (id) async => state(rev: 7, lastSeq: 1);
      expect(await c.setPin(null), isNull);
      expect(c.pin, isNull);
    });

    test('members cannot pin, a read-only chat cannot pin', () async {
      final a = msg('a', 1, 1);
      final member = await Harness().open(state(rev: 5, lastSeq: 1), [a]);
      expect(member.canPinMessage(a), isFalse);
      final ro = await Harness().open(
          state(rev: 5, lastSeq: 1, canModerate: true, canPost: false,
              readOnly: 'draft'),
          [a]);
      expect(ro.canPinMessage(a), isFalse);
    });

    test('already_pinned counts as success', () async {
      final h = Harness();
      final c = await h.open(state(rev: 5, lastSeq: 1, canModerate: true), [msg('a', 1, 1)]);
      h.transport.onPin = (id) async => throw const ChatFailure(
          status: 409, code: ChatErrorCode.alreadyPinned);
      expect(await c.setPin('a'), isNull);
    });

    test('not_admin is returned', () async {
      final h = Harness();
      final c = await h.open(state(rev: 5, lastSeq: 1, canModerate: true), [msg('a', 1, 1)]);
      h.transport.onPin = (id) async =>
          throw const ChatFailure(status: 403, code: ChatErrorCode.notAdmin);
      expect((await c.setPin('a'))!.code, ChatErrorCode.notAdmin);
    });
  });

  group('read state', () {
    test('marking read is debounced and only grows', () async {
      final h = Harness();
      final c = await h.open(state(rev: 5, lastSeq: 5, my: 1), [msg('a', 5, 5)]);
      c.reportViewed(2);
      c.reportViewed(3);
      c.reportViewed(5);
      c.reportViewed(4); // lower: ignored
      await settle();
      expect(h.transport.calls.where((x) => x.startsWith('read')), isEmpty);
      h.clock.advance(const Duration(seconds: 1));
      await settle();
      expect(h.transport.calls.where((x) => x.startsWith('read')), ['read:5']);
      expect(c.myReadSeq, 5);
      c.reportViewed(5); // not above: nothing more
      c.reportViewed(1);
      h.clock.advance(const Duration(seconds: 2));
      await settle();
      expect(h.transport.calls.where((x) => x.startsWith('read')), ['read:5']);
    });

    test('closing the chat sends the position that still waits', () async {
      final h = Harness();
      final c = await h.open(state(rev: 5, lastSeq: 5, my: 1), [msg('a', 5, 5)]);
      c.reportViewed(5);
      final flushed = c.flushRead();
      c.dispose();
      await flushed;
      h.clock.advance(const Duration(seconds: 2));
      await settle();
      expect(h.transport.calls.where((x) => x.startsWith('read')), ['read:5']);
    });

    test('closing a chat that was read already sends nothing', () async {
      final h = Harness();
      final c = await h.open(state(rev: 5, lastSeq: 5, my: 5), [msg('a', 5, 5)]);
      c.reportViewed(5);
      await c.flushRead();
      c.dispose();
      expect(h.transport.calls.where((x) => x.startsWith('read')), isEmpty);
    });

    test('unread counts others\' live messages after my position; the divider '
        'marks the first unread and stays put', () async {
      final h = Harness(sockets: true);
      final c = await h.open(state(rev: 5, lastSeq: 3, my: 1, unread: 2), [
        msg('a', 1, 1),
        msg('b', 2, 2, sender: 'u2'),
        msg('c', 3, 3, sender: me),
      ]);
      expect(c.unreadCount, 1, reason: 'b only; own messages are not unread');
      var dividerAt = c.items.indexWhere((i) => i is UnreadDividerItem);
      expect(dividerAt, greaterThan(0));
      expect((c.items[dividerAt + 1] as MessageItem).message.id, 'b');
      final s = await h.connect(c);
      s.serverSend(h.changeFrame(6, msgJson(msg('d', 4, 6, sender: 'u2'))));
      await settle();
      expect(c.unreadCount, 2);
      dividerAt = c.items.indexWhere((i) => i is UnreadDividerItem);
      expect((c.items[dividerAt + 1] as MessageItem).message.id, 'b');
      c.reportViewed(4);
      h.clock.advance(const Duration(seconds: 1));
      await settle();
      expect(c.unreadCount, 0);
      c.clearUnreadDivider();
      expect(c.items.whereType<UnreadDividerItem>(), isEmpty);
      h.dispose();
    });

    test('deleted messages are not unread', () async {
      final c = await Harness().open(state(rev: 5, lastSeq: 2), [
        msg('a', 1, 1, tombstone: true, sender: 'u2'),
        msg('b', 2, 2, sender: 'u2'),
      ]);
      expect(c.unreadCount, 1);
    });
  });

  group('items', () {
    test('date separators and sender grouping', () async {
      final h = Harness();
      final c = await h.open(state(rev: 5, lastSeq: 3, my: 3), [
        msg('a', 1, 1, createdAt: DateTime(2026, 12, 3, 23, 30)),
        msg('b', 2, 2, createdAt: DateTime(2026, 12, 4, 0, 10)),
        msg('c', 3, 3, createdAt: DateTime(2026, 12, 4, 0, 11)),
      ]);
      final kinds = c.items.map((i) => i.runtimeType.toString()).toList();
      expect(kinds, [
        'DateSeparatorItem', 'MessageItem', 'DateSeparatorItem',
        'MessageItem', 'MessageItem',
      ]);
      final items = c.items.whereType<MessageItem>().toList();
      expect(items[0].showSender, isTrue);
      expect(items[1].showSender, isTrue, reason: 'after a separator');
      expect(items[2].showSender, isFalse, reason: 'same sender as before');
    });

    test('pending and failed entries come after all server messages', () async {
      final h = Harness();
      final c = await h.open(state(rev: 5, lastSeq: 1), [msg('a', 1, 1)]);
      h.transport.onSend = (m) async => throw const ChatFailure.offline();
      await c.send('one');
      await c.send('two');
      await settle();
      expect(c.items.last, isA<OutboxItem>());
      expect(c.items.whereType<OutboxItem>().map((e) => e.entry.body), ['one', 'two']);
    });
  });

  group('typing', () {
    test('sends at most one frame per 3 s, only when posting is allowed',
        () async {
      final h = Harness(sockets: true);
      final c = await h.open(state(rev: 5, lastSeq: 1), [msg('a', 1, 1)]);
      final s = await h.connect(c);
      for (var i = 0; i < 5; i++) {
        c.userTyping();
      }
      expect(s.framesOf('typing'), hasLength(1));
      h.clock.advance(const Duration(milliseconds: 2900));
      c.userTyping();
      expect(s.framesOf('typing'), hasLength(1));
      h.clock.advance(const Duration(milliseconds: 200));
      c.userTyping();
      expect(s.framesOf('typing'), hasLength(2));
      expect(s.framesOf('typing').first['group_id'], ref.tenantId);
      h.dispose();
    });

    test('a read-only conversation sends no typing frame', () async {
      final h = Harness(sockets: true);
      final c = await h.open(
          state(rev: 5, lastSeq: 1, canPost: false, readOnly: 'cancelled'),
          [msg('a', 1, 1)]);
      final s = await h.connect(c);
      c.userTyping();
      expect(s.framesOf('typing'), isEmpty);
      h.dispose();
    });

    test('receiving: shown for ttl, removed when a message of that user arrives',
        () async {
      final h = Harness(sockets: true);
      h.transport.onMembers = () async => const [ChatMember(userId: 'u2', name: 'Ali')];
      final c = await h.open(state(rev: 5, lastSeq: 1), [msg('a', 1, 1)]);
      final s = await h.connect(c);
      Map<String, Object?> typing(String u) => {
            't': 'typing', 'group_id': ref.tenantId, 'kind': ref.kind,
            'subject_id': ref.subjectId, 'user_id': u, 'ttl': 5
          };
      s.serverSend(typing('u2'));
      await settle();
      expect(c.typingNames, ['Ali']);
      h.clock.advance(const Duration(seconds: 4));
      s.serverSend(typing('u2')); // refreshed
      await settle();
      h.clock.advance(const Duration(seconds: 4));
      expect(c.typingUserIds, ['u2']);
      h.clock.advance(const Duration(seconds: 2));
      expect(c.typingUserIds, isEmpty);
      s.serverSend(typing('u2'));
      s.serverSend(typing(me)); // never myself
      await settle();
      expect(c.typingUserIds, ['u2']);
      s.serverSend(h.changeFrame(6, msgJson(msg('b', 2, 6, sender: 'u2'))));
      await settle();
      expect(c.typingUserIds, isEmpty);
      h.dispose();
    });
  });

  group('composer controller', () {
    test('mention picking records a range that follows edits', () {
      final cc = ChatComposerController();
      cc.text.value = const TextEditingValue(
          text: 'hi @al', selection: TextSelection.collapsed(offset: 6));
      expect(cc.mentionQuery, 'al');
      cc.insertMention(const ChatMember(userId: 'u2', name: 'Ali'));
      expect(cc.text.text, 'hi @Ali ');
      expect(cc.mentions.single.start, 3);
      expect(cc.mentions.single.end, 7);
      expect(cc.mentionQuery, isNull);
      // Typing in front shifts the range.
      cc.text.value = const TextEditingValue(
          text: 'oh hi @Ali ', selection: TextSelection.collapsed(offset: 11));
      expect(cc.mentions.single.start, 6);
      // Editing the name drops it.
      cc.text.value = const TextEditingValue(
          text: 'oh hi @Alx ', selection: TextSelection.collapsed(offset: 10));
      expect(cc.mentions, isEmpty);
      cc.dispose();
    });

    test('an @ inside a word is not a mention query', () {
      final cc = ChatComposerController();
      cc.text.value = const TextEditingValue(
          text: 'mail me@x', selection: TextSelection.collapsed(offset: 9));
      expect(cc.mentionQuery, isNull);
      cc.dispose();
    });

    test('editing restores the mentions of the stored body', () {
      final cc = ChatComposerController();
      cc.startEdit(msg('m', 1, 1,
          body: '\u{1F389} @Ali hi',
          mentions: const [Mention(userId: 'u2', offset: 2, length: 4)]));
      expect(cc.editing, isNotNull);
      expect(cc.mentions.single.start, 3, reason: 'UTF-16 index after the emoji');
      expect(cc.mentions.single.end, 7);
      cc.cancelContext();
      expect(cc.text.text, isEmpty);
      cc.dispose();
    });
  });
}
