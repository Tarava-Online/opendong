import 'package:chat_kit/chat_kit.dart';
import 'package:chat_kit/testing.dart';

import 'fakes.dart';

/// Everything a controller test needs, wired together.
class Harness {
  Harness({bool sockets = false}) {
    if (sockets) {
      manager = ChatSocketManager(
        transport: transport,
        factory: factory,
        auth: auth,
        clock: clock,
        random: FullRandom(),
      );
    }
  }

  final FakeTransport transport = FakeTransport();
  final MemoryChatStore store = MemoryChatStore();
  final FakeAuth auth = FakeAuth();
  final FakeChatClock clock = FakeChatClock();
  final RecordingEvictor evictor = RecordingEvictor();
  final FakeSocketFactory factory = FakeSocketFactory();
  ChatSocketManager? manager;
  int _ids = 0;

  ChatController make() => ChatController(
        ref: ref,
        transport: transport,
        store: store,
        auth: auth,
        clock: clock,
        sockets: manager,
        evictor: evictor,
        random: FullRandom(),
        newId: () => 'cid-${++_ids}',
      );

  /// Serves a first load: [st] and one page of [msgs].
  void serve(ConversationState st, List<ChatMessage> msgs,
      {int? pageRev, bool hasMore = false}) {
    transport.onState = () async => st;
    transport.onMessages = (b, l) async =>
        MessagePage(messages: msgs, hasMore: hasMore, rev: pageRev ?? st.rev);
  }

  Future<ChatController> open(ConversationState st, List<ChatMessage> msgs,
      {int? pageRev, bool hasMore = false}) async {
    serve(st, msgs, pageRev: pageRev, hasMore: hasMore);
    final c = make();
    await c.open();
    await c.idle;
    return c;
  }

  /// Connects the socket and answers `ready` and the `ack` of [st].
  Future<FakeSocket> connect(ChatController c, {int? ackRev}) async {
    await settle();
    final s = factory.last;
    s.serverSend({'t': 'ready', 'ping_seconds': 25});
    await settle();
    s.serverSend({
      't': 'ack',
      'id': '1',
      'op': 'sub',
      'group_id': ref.tenantId,
      'kind': ref.kind,
      'subject_id': ref.subjectId,
      'rev': ackRev ?? c.syncedRev,
      'my_read_seq': 0,
      'others_read_seq': 0,
      'can_post': c.canPost,
      'can_moderate': c.canModerate,
      'read_only_reason': c.readOnlyReason,
    });
    await settle();
    return s;
  }

  Map<String, Object?> changeFrame(int rev, Map<String, Object?>? change) => {
        't': 'change',
        'group_id': ref.tenantId,
        'kind': ref.kind,
        'subject_id': ref.subjectId,
        'rev': rev,
        'change': change,
      };

  void dispose() => manager?.dispose();
}

Map<String, Object?> msgJson(ChatMessage m) =>
    {'type': 'message', 'rev': m.rev, 'message': m.toJson()};
