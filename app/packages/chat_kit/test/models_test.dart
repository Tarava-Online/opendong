import 'package:chat_kit/chat_kit.dart';
import 'package:flutter_test/flutter_test.dart';

// The example of ADR-0010.
const messageJson = {
  'id': '3f0c9a4e-5b0a-4f43-9d3e-7f2b6a1c8d10',
  'seq': 41,
  'rev': 57,
  'client_msg_id': '9a1d2c33-0d4e-4c55-8f0a-1b2c3d4e5f60',
  'sender': {'user_id': 'u1', 'name': 'Sara', 'deleted': false},
  'body': '@Ali please bring bread',
  'mentions': [
    {'user_id': 'u2', 'offset': 0, 'length': 4}
  ],
  'reply_to': {
    'message_id': '1b2c',
    'seq': 39,
    'state': 'visible',
    'sender': {'user_id': null, 'name': 'Reza', 'deleted': true},
    'excerpt': 'What is still missing?'
  },
  'reactions': [
    {
      'reaction': 'thumbs_up',
      'count': 1,
      'user_ids': ['u2']
    }
  ],
  'attachment': null,
  'created_at': '2026-12-04T17:20:05.123456Z',
  'edited_at': null,
  'deleted_at': null,
  'deleted_by': null,
};

void main() {
  group('ChatMessage', () {
    test('parses the ADR example', () {
      final m = ChatMessage.fromJson(messageJson);
      expect(m.seq, 41);
      expect(m.rev, 57);
      expect(m.sender.name, 'Sara');
      expect(m.mentions.single.length, 4);
      expect(m.replyTo!.state, ReplyState.visible);
      expect(m.replyTo!.sender!.deleted, isTrue);
      expect(m.replyTo!.sender!.userId, isNull);
      expect(m.reactions.single.userIds, ['u2']);
      expect(m.createdAt, DateTime.utc(2026, 12, 4, 17, 20, 5, 123, 456));
      expect(m.isTombstone, isFalse);
    });

    test('unknown fields are ignored and absent optional fields are null', () {
      final m = ChatMessage.fromJson({
        'id': 'a',
        'seq': 1,
        'rev': 1,
        'client_msg_id': 'c',
        'sender': {'name': 'X'},
        'body': 'hi',
        'created_at': '2026-12-04T10:00:00Z',
        'brand_new_field': {'x': 1},
      });
      expect(m.sender.userId, isNull);
      expect(m.replyTo, isNull);
      expect(m.editedAt, isNull);
      expect(m.mentions, isEmpty);
      expect(m.reactions, isEmpty);
    });

    test('a tombstone never keeps text, whatever the payload says', () {
      final m = ChatMessage.fromJson({
        ...messageJson,
        'deleted_at': '2026-12-04T17:25:40Z',
        'deleted_by': 'self',
      });
      expect(m.isTombstone, isTrue);
      expect(m.body, isNull);
      expect(m.mentions, isEmpty);
      expect(m.reactions, isEmpty);
      expect(m.replyTo, isNull);
      expect(m.toJson().toString().contains('bread'), isFalse);
    });

    test('toJson round-trips', () {
      final m = ChatMessage.fromJson(messageJson);
      final again = ChatMessage.fromJson(m.toJson());
      expect(again.toJson(), m.toJson());
    });

    test('garbage does not throw', () {
      expect(() => ChatMessage.fromJson('nope'), returnsNormally);
      expect(() => ChatMessage.fromJson({'seq': 'x', 'sender': 5}), returnsNormally);
    });

    test('reply preview excerpt is only kept for visible previews', () {
      final p = ReplyPreview.fromJson(
          {'message_id': 'a', 'seq': 1, 'state': 'deleted', 'excerpt': 'leak'});
      expect(p.excerpt, isNull);
      expect(ReplyPreview.fromJson({'state': 'something_new'}).state,
          ReplyState.unknown);
    });

    test('excerpt is the first 120 code points', () {
      final long = '\u{1F389}' * 130;
      final p = ReplyPreview.of(ChatMessage.fromJson({
        ...messageJson,
        'body': long,
      }));
      expect(TextOffsets.length(p.excerpt!), 120);
    });
  });

  group('changes', () {
    test('all four item types and an unknown one', () {
      final page = ChangePage.fromJson({
        'changes': [
          {'type': 'hidden', 'rev': 61, 'message_id': 'x', 'seq': 12},
          {'type': 'pin', 'rev': 62, 'pin': null},
          {'type': 'message', 'rev': 63, 'message': messageJson},
          {'type': 'sender_deleted', 'rev': 64, 'user_id': 'u9', 'name': null},
          {'type': 'from_the_future', 'rev': 65},
          {'type': 'message', 'rev': 66},
          'junk',
        ],
        'rev': 66,
        'next_rev': 66,
        'has_more': false,
        'my_read_seq': 40,
        'others_read_seq': 41,
      });
      expect(page.changes[0], isA<HiddenChange>());
      expect((page.changes[1] as PinChange).pin, isNull);
      expect((page.changes[2] as MessageChange).message.seq, 41);
      expect((page.changes[3] as SenderDeletedChange).name, isNull);
      expect(page.changes[4], isA<UnknownChange>());
      expect(page.changes[5], isA<UnknownChange>());
      expect(page.changes, hasLength(6));
      expect(page.othersReadSeq, 41);
    });

    test('state with and without pin', () {
      final s = ConversationState.fromJson({
        'kind': 'event',
        'subject_id': 's',
        'rev': 3,
        'last_seq': 2,
        'my_read_seq': 1,
        'others_read_seq': 2,
        'unread': 1,
        'can_post': true,
        'can_moderate': false,
        'read_only_reason': null,
        'pin': {
          'message': messageJson,
          'pinned_at': '2026-12-04T17:30:00Z',
          'pinned_by_user_id': null
        },
        'reaction_set': 1,
      });
      expect(s.pin!.message.seq, 41);
      expect(s.pin!.pinnedByUserId, isNull);
      expect(ConversationState.fromJson({'rev': 1}).pin, isNull);
    });
  });

  group('errors and reactions', () {
    test('every contract code parses, unknown maps to unknown', () {
      const codes = [
        'invalid_message', 'invalid_mention', 'invalid_reaction',
        'unauthenticated', 'chat_read_only', 'not_message_editor', 'not_admin',
        'not_found', 'sender_deleted', 'message_deleted', 'edit_window_closed',
        'client_msg_id_conflict', 'already_pinned', 'limit_reached',
        'rate_limited', 'unavailable',
      ];
      for (final c in codes) {
        expect(ChatErrorCode.parse(c).wire, c);
      }
      expect(ChatErrorCode.parse('brand_new'), ChatErrorCode.unknown);
      expect(ChatErrorCode.parse(null), ChatErrorCode.unknown);
      expect(parseErrorBody({'error': 'not_admin'}), ChatErrorCode.notAdmin);
    });

    test('retryable failures', () {
      expect(const ChatFailure.offline().isRetryable, isTrue);
      expect(const ChatFailure(status: 503).isRetryable, isTrue);
      expect(const ChatFailure(status: 429).isRetryable, isTrue);
      for (final s in [400, 403, 404, 409]) {
        expect(ChatFailure(status: s).isRetryable, isFalse, reason: '$s');
      }
    });

    test('the reaction set has twelve keys with emoji', () {
      expect(chatReactionKeys, hasLength(12));
      expect(chatReactionEmoji.keys.toSet(), chatReactionKeys.toSet());
      expect(chatReactionEmoji['heart'], '❤️');
      expect(isKnownReaction('thumbs_up'), isTrue);
      expect(isKnownReaction('shrug'), isFalse);
    });

    test('a reaction key the client does not know is parsed but not known', () {
      final m = ChatMessage.fromJson({
        ...messageJson,
        'reactions': [
          {'reaction': 'new_key', 'count': 2, 'user_ids': []}
        ]
      });
      expect(m.reactions.single.isKnown, isFalse);
    });
  });
}
