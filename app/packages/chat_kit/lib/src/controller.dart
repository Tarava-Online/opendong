import 'dart:async';
import 'dart:math';

import 'package:flutter/foundation.dart';

import 'errors.dart';
import 'interfaces.dart';
import 'models.dart';
import 'reactions.dart';
import 'socket_manager.dart';
import 'store.dart';
import 'text_offsets.dart';

enum ChatPhase { idle, loading, ready, error, lostAccess, ended }

/// Ticks of an own message. Never taken back.
enum ChatTick { pending, failed, sent, seen }

/// A mention the user picked in the composer: [start] and [end] are UTF-16
/// indexes into the text being sent (as the text field reports them).
class MentionDraft {
  const MentionDraft(
      {required this.userId, required this.start, required this.end});
  final String userId;
  final int start;
  final int end;
}

sealed class ChatListItem {
  const ChatListItem();
}

class MessageItem extends ChatListItem {
  const MessageItem(this.message,
      {required this.isMine, this.tick, required this.showSender});
  final ChatMessage message;
  final bool isMine;
  final ChatTick? tick;
  final bool showSender;
}

class OutboxItem extends ChatListItem {
  const OutboxItem(this.entry);
  final OutboxEntry entry;
  ChatTick get tick =>
      entry.status == OutboxStatus.failed ? ChatTick.failed : ChatTick.pending;
}

class DateSeparatorItem extends ChatListItem {
  const DateSeparatorItem(this.day);
  final DateTime day;
}

class UnreadDividerItem extends ChatListItem {
  const UnreadDividerItem(this.count);
  final int count;
}

/// One controller per conversation: plain [ChangeNotifier], no state
/// management package. Implements the sync rules of ADR-0010 and the socket
/// duties of contract/chat-ws.md section 8.
class ChatController extends ChangeNotifier implements ChatConversationSink {
  ChatController({
    required this.ref,
    required this.transport,
    required this.store,
    required this.auth,
    this.clock = const SystemChatClock(),
    this.sockets,
    this.evictor = const NoopChatCacheEvictor(),
    Random? random,
    String Function()? newId,
    this.pageSize = 50,
    this.gapWait = const Duration(seconds: 1),
    this.pollInterval = const Duration(seconds: 10),
    this.readDebounce = const Duration(milliseconds: 800),
    this.typingThrottle = const Duration(seconds: 3),
  })  : _random = random ?? Random(),
        _newId = newId ?? _uuidV4;

  @override
  final ConversationRef ref;
  final ChatTransport transport;
  final ChatStore store;
  final ChatAuth auth;
  final ChatClock clock;
  final ChatSocketManager? sockets;
  final ChatCacheEvictor evictor;
  final int pageSize;
  final Duration gapWait;
  final Duration pollInterval;
  final Duration readDebounce;
  final Duration typingThrottle;
  final Random _random;
  final String Function() _newId;

  static const Duration editWindow = Duration(hours: 48);
  static const List<int> retryDelaysSeconds = [1, 2, 4, 8, 16, 30];

  // ---- state ----
  ChatPhase _phase = ChatPhase.idle;
  ChatFailure? _error;
  bool _offline = false;
  bool _disposed = false;
  bool _loaded = false;
  bool _visible = true;

  final List<ChatMessage> _msgs = [];
  final Map<String, ChatMessage> _byId = {};
  final Map<String, int> _observedRev = {};
  Set<String> _tombstones = {};
  Set<String> _hidden = {};
  List<OutboxEntry> _outbox = [];
  ChatPin? _pin;
  int _pinRev = 0;
  int _syncedRev = 0;
  int _knownHead = 0;
  int _myRead = 0;
  int _othersRead = 0;
  int _lastSeq = 0;
  int _serverUnread = 0;
  bool _canPost = false;
  bool _canModerate = false;
  String? _readOnlyReason;
  List<ChatMember> _members = [];
  bool _hasMoreHistory = false;
  bool _loadingOlder = false;
  int? _dividerBase;

  ChatStoreBatch _batch = ChatStoreBatch();
  Future<void> _storeChain = Future.value();
  final Map<int, ChatChange?> _buffer = {};
  Timer? _gapTimer;
  Timer? _pollTimer;
  Timer? _readTimer;
  Timer? _retryTimer;
  Future<void>? _catching;
  bool _catchAgain = false;
  bool _pumping = false;
  final List<(int, ChatChange?)> _early = [];
  int _wantRead = 0;
  DateTime? _lastTypingSent;
  final Map<String, Timer> _typing = {};
  StreamSubscription<void>? _sessionSub;
  final StreamController<ChatFailure> _failures =
      StreamController<ChatFailure>.broadcast();

  // ---- public read access ----
  ChatPhase get phase => _phase;
  ChatFailure? get error => _error;
  bool get isOffline => _offline;
  String get myUserId => auth.userId;
  bool get canPost => _canPost;
  bool get canModerate => _canModerate;
  String? get readOnlyReason => _readOnlyReason;
  ChatPin? get pin => _pin;
  List<ChatMember> get members => List.unmodifiable(_members);
  bool get hasMoreHistory => _hasMoreHistory;
  bool get loadingOlder => _loadingOlder;
  int get syncedRev => _syncedRev;
  int get myReadSeq => _myRead;
  int get othersReadSeq => _othersRead;
  int get lastSeq => _lastSeq;
  List<ChatMessage> get messages => List.unmodifiable(_msgs);
  List<OutboxEntry> get outbox => List.unmodifiable(_outbox);
  bool get isEmpty => _msgs.isEmpty && _outbox.isEmpty;

  /// Failed actions (edit, delete, react, pin) for the UI to show.
  Stream<ChatFailure> get failures => _failures.stream;

  /// Connection of the shared socket; `disconnected` without a manager.
  ChatConnectionState get connection =>
      sockets?.state ?? ChatConnectionState.disconnected;

  /// Resolves when every store write queued so far is done.
  Future<void> get idle => _storeChain;

  /// User ids typing now (not me).
  List<String> get typingUserIds => _typing.keys.toList();

  List<String> get typingNames => [
        for (final id in _typing.keys) _nameOf(id),
      ];

  String _nameOf(String userId) {
    for (final m in _members) {
      if (m.userId == userId) return m.name;
    }
    for (final m in _msgs.reversed) {
      if (m.sender.userId == userId) return m.sender.name;
    }
    return '';
  }

  /// Unread messages of others after my read position.
  int get unreadCount {
    final oldest = _msgs.isEmpty ? null : _msgs.first.seq;
    final coversAll = oldest == null
        ? !_hasMoreHistory
        : (oldest <= _myRead + 1 || !_hasMoreHistory);
    var local = 0;
    for (final m in _msgs) {
      if (m.seq > _myRead && !m.isTombstone && !_isMine(m)) local++;
    }
    return coversAll ? local : max(local, _serverUnread);
  }

  bool _isMine(ChatMessage m) => m.sender.userId == auth.userId;

  ChatTick? tickFor(ChatMessage m) {
    if (!_isMine(m)) return null;
    return m.seq <= _othersRead ? ChatTick.seen : ChatTick.sent;
  }

  // ---- list ----
  List<ChatListItem> get items {
    final out = <ChatListItem>[];
    DateTime? day;
    var dividerPlaced = false;
    String? prevSender;
    for (final m in _msgs) {
      final local = m.createdAt.toLocal();
      final d = DateTime(local.year, local.month, local.day);
      if (day != d) {
        out.add(DateSeparatorItem(d));
        day = d;
        prevSender = null;
      }
      final mine = _isMine(m);
      if (!dividerPlaced &&
          _dividerBase != null &&
          m.seq > _dividerBase! &&
          !mine &&
          !m.isTombstone) {
        out.add(UnreadDividerItem(unreadCount));
        dividerPlaced = true;
        prevSender = null;
      }
      final senderKey = m.sender.userId ?? 'deleted:${m.sender.name}';
      out.add(MessageItem(m,
          isMine: mine,
          tick: tickFor(m),
          showSender: !mine && prevSender != senderKey));
      prevSender = senderKey;
    }
    for (final e in _outbox) {
      out.add(OutboxItem(e));
    }
    return out;
  }

  /// The unread divider stays where it was when the chat opened; the view
  /// clears it when the user has read on.
  void clearUnreadDivider() {
    if (_dividerBase == null) return;
    _dividerBase = null;
    _notify();
  }

  // ---- permissions (hints only; the server decides) ----
  bool canEdit(ChatMessage m) =>
      _canPost &&
      _isMine(m) &&
      !m.isTombstone &&
      clock.now().difference(m.createdAt) <= editWindow;
  bool canDeleteForEveryone(ChatMessage m) =>
      !m.isTombstone && (_isMine(m) || _canModerate);
  bool canDeleteForMe(ChatMessage m) => true;
  bool canReply(ChatMessage m) =>
      _canPost && !m.isTombstone && !m.sender.deleted;
  bool canReact(ChatMessage m) =>
      _canPost && !m.isTombstone && !m.sender.deleted;
  bool canPinMessage(ChatMessage m) =>
      _canModerate && _canPost && !m.isTombstone;
  bool isPinned(ChatMessage m) => _pin?.message.id == m.id;

  // ---- lifecycle ----
  Future<void> open() async {
    if (_phase != ChatPhase.idle) return;
    _phase = ChatPhase.loading;
    _notify();
    _sessionSub = auth.sessionEnded.listen((_) => unawaited(_sessionOver()));
    await _loadFromStore();
    sockets?.attach(ref, this);
    sockets?.addListener(_onConnectionChanged);
    final cached = _syncedRev > 0 || _msgs.isNotEmpty;
    if (cached) {
      _phase = ChatPhase.ready;
      _notify();
    }
    await _initialSync(cached: cached);
    _loaded = true;
    final early = [..._early];
    _early.clear();
    for (final (rev, change) in early) {
      _handleFrame(rev, change);
    }
    _updatePolling();
    unawaited(_pump());
  }

  /// Retry after a failed first load.
  Future<void> retryLoad() async {
    if (_phase != ChatPhase.error) return;
    _phase = ChatPhase.loading;
    _error = null;
    _notify();
    await _initialSync(cached: false);
    _updatePolling();
    unawaited(_pump());
  }

  void setVisible(bool visible) {
    _visible = visible;
    _updatePolling();
  }

  Future<void> _loadFromStore() async {
    final meta = await store.meta(ref);
    _tombstones = await store.tombstoneIds(ref);
    _hidden = await store.hiddenIds(ref);
    _outbox = await store.outbox(ref);
    if (meta != null) {
      _syncedRev = meta.syncedRev;
      _pinRev = meta.pinRev;
      _myRead = meta.myReadSeq;
      _othersRead = meta.othersReadSeq;
      _lastSeq = meta.lastSeq;
      _serverUnread = meta.unread;
      _canPost = meta.canPost;
      _canModerate = meta.canModerate;
      _readOnlyReason = meta.readOnlyReason;
      _pin = meta.pin;
      _members = [...meta.members];
      _hasMoreHistory = meta.hasMoreHistory;
      _knownHead = meta.syncedRev;
      for (final m in await store.messages(ref, limit: pageSize)) {
        _put(m);
      }
    }
    _dividerBase = _myRead;
  }

  Future<void> _initialSync({required bool cached}) async {
    try {
      if (!cached) {
        await _firstLoad();
      } else {
        final st = await transport.state(ref);
        _applyState(st);
        if (st.rev < _syncedRev && _pin != null) {
          final fresh = await _freshen([_pin!.message], st.rev);
          if (fresh.isEmpty) {
            _pin = null;
          } else {
            _pin = _pin!.withMessage(fresh.first);
          }
        }
        _commit();
        await _catchUp();
        if (_members.isEmpty) unawaited(_loadMembers());
      }
      _offline = false;
      _error = null;
      if (_phase != ChatPhase.lostAccess) _phase = ChatPhase.ready;
    } on ChatFailure catch (f) {
      if (f.isNotFound) {
        await _lost();
        return;
      }
      _offline = f.offline;
      if (!cached) {
        _error = f;
        _phase = ChatPhase.error;
      }
    }
    _notify();
  }

  /// Rule 2: state and newest page, `synced_rev = min(state.rev, page.rev)`.
  Future<void> _firstLoad() async {
    final results = await Future.wait([
      transport.state(ref),
      transport.messages(ref, limit: pageSize),
    ]);
    final st = results[0] as ConversationState;
    final page = results[1] as MessagePage;
    _syncedRev = min(st.rev, page.rev);
    _knownHead = max(st.rev, page.rev);
    _hasMoreHistory = page.hasMore;
    _applyState(st, firstLoad: true);
    _forceInsert = true;
    for (final m in page.messages) {
      _applyMessage(m, insert: true, itemRev: null);
    }
    _forceInsert = false;
    _dividerBase = _myRead;
    _commit();
    unawaited(_loadMembers());
    // Not the single-flight catch-up: reload() runs inside it.
    await _catchOnce();
  }

  Future<void> _loadMembers() async {
    try {
      _members = await transport.members(ref);
      _commit();
    } on ChatFailure catch (f) {
      if (f.isNotFound) await _lost();
    }
  }

  /// Rule 7: reload drops cache, pin, members and revs; never the outbox, and
  /// keeps the tombstone and hidden ids.
  Future<void> reload() async {
    _gapTimer?.cancel();
    _buffer.clear();
    _msgs.clear();
    _byId.clear();
    _observedRev.clear();
    _pin = null;
    _pinRev = 0;
    _syncedRev = 0;
    _knownHead = 0;
    _members = [];
    _batch = ChatStoreBatch();
    _storeChain = _storeChain.then((_) => store.reset(ref));
    await _storeChain;
    try {
      await _firstLoad();
      _offline = false;
    } on ChatFailure catch (f) {
      if (f.isNotFound) {
        await _lost();
      } else {
        _offline = f.offline;
        _error = f;
      }
    }
    _notify();
  }

  Future<void> _lost() async {
    _cancelTimers();
    _phase = ChatPhase.lostAccess;
    _msgs.clear();
    _byId.clear();
    _pin = null;
    _outbox = [];
    _tombstones = {};
    _hidden = {};
    _batch = ChatStoreBatch();
    _storeChain = _storeChain.then((_) => store.wipeConversation(ref));
    await _storeChain;
    _notify();
  }

  Future<void> _sessionOver() async {
    _cancelTimers();
    _phase = ChatPhase.ended;
    _msgs.clear();
    _byId.clear();
    _pin = null;
    _outbox = [];
    _batch = ChatStoreBatch();
    _storeChain = _storeChain.then((_) => store.wipeAll());
    await _storeChain;
    _notify();
  }

  void _cancelTimers() {
    _gapTimer?.cancel();
    _pollTimer?.cancel();
    _readTimer?.cancel();
    _retryTimer?.cancel();
    for (final t in _typing.values) {
      t.cancel();
    }
    _typing.clear();
  }

  @override
  void dispose() {
    _disposed = true;
    _cancelTimers();
    sockets?.removeListener(_onConnectionChanged);
    sockets?.detach(ref);
    unawaited(_sessionSub?.cancel());
    unawaited(_failures.close());
    super.dispose();
  }

  // ---- in-memory cache ----
  void _put(ChatMessage m) {
    final old = _byId[m.id];
    if (old != null) {
      final i = _msgs.indexWhere((x) => x.id == m.id);
      if (i >= 0) _msgs[i] = m;
    } else {
      var i = _msgs.length;
      while (i > 0 && _msgs[i - 1].seq > m.seq) {
        i--;
      }
      _msgs.insert(i, m);
    }
    _byId[m.id] = m;
  }

  void _removeFromCache(String id) {
    _byId.remove(id);
    _msgs.removeWhere((x) => x.id == id);
  }

  void _notify() {
    if (!_disposed) notifyListeners();
  }

  ConversationMeta _meta() => ConversationMeta(
        syncedRev: _syncedRev,
        pinRev: _pinRev,
        myReadSeq: _myRead,
        othersReadSeq: _othersRead,
        lastSeq: _lastSeq,
        unread: _serverUnread,
        canPost: _canPost,
        canModerate: _canModerate,
        readOnlyReason: _readOnlyReason,
        pin: _pin,
        members: _members,
        hasMoreHistory: _hasMoreHistory,
      );

  /// Writes the pending changes to the store and tells listeners.
  void _commit() {
    if (_phase == ChatPhase.lostAccess || _phase == ChatPhase.ended) return;
    _batch.meta = _meta();
    final b = _batch;
    _batch = ChatStoreBatch();
    _storeChain = _storeChain.then((_) => store.apply(ref, b)).catchError(
        (Object _) {}); // A failing cache must not break the chat.
    _notify();
  }

  // ---- applying server state ----
  void _applyState(ConversationState st, {bool firstLoad = false}) {
    _canPost = st.canPost;
    _canModerate = st.canModerate;
    _readOnlyReason = st.readOnlyReason;
    _lastSeq = max(_lastSeq, st.lastSeq);
    _myRead = max(_myRead, st.myReadSeq);
    _othersRead = max(_othersRead, st.othersReadSeq);
    _serverUnread = st.unread;
    _knownHead = max(_knownHead, st.rev);
    // Rule 1: the pin of a state applies only if its rev is not lower than
    // the rev of the last applied pin change; it counts as applied at st.rev.
    if (st.rev >= _pinRev || firstLoad) {
      _pinRev = st.rev;
      final p = st.pin;
      if (p == null || _tombstones.contains(p.message.id) ||
          _hidden.contains(p.message.id) || p.message.isTombstone) {
        _pin = null;
      } else {
        _pin = p.withMessage(_sanitize(p.message));
      }
      if (p != null) _applyMessage(p.message, insert: false, itemRev: null);
    }
  }

  ChatMessage _sanitize(ChatMessage m) {
    final r = m.replyTo;
    if (r == null) return m;
    if (_hidden.contains(r.messageId)) return m.copyWith(replyTo: r.asHidden());
    if (_tombstones.contains(r.messageId)) {
      return m.copyWith(replyTo: r.asDeleted());
    }
    if (r.state == ReplyState.unknown) return m.copyWith(replyTo: r.asHidden());
    return m;
  }

  /// Applies the state of one message from any source. [itemRev] is the rev
  /// of the change item (null for HTTP data); an uncached message is inserted
  /// only if it is new (`itemRev > synced_rev`, or from HTTP) and not older
  /// than the oldest cached one (rule 4).
  void _applyMessage(ChatMessage input,
      {required bool insert, required int? itemRev}) {
    final m = _sanitize(input);
    if (_hidden.contains(m.id)) return;
    final cached = _byId[m.id];
    final known = cached?.rev ?? _observedRev[m.id] ?? 0;
    final newer = m.rev > known;
    var stored = false;
    if (cached != null) {
      if (newer) {
        _put(m);
        stored = true;
      }
    } else if (insert && _mayInsert(m, itemRev)) {
      _put(m);
      stored = true;
      if (!m.isTombstone && !_isMine(m) && m.seq > _myRead) _serverUnread++;
    }
    if (newer) _observedRev[m.id] = m.rev;
    _reconcile(m);
    if (m.sender.userId != null && _typing.containsKey(m.sender.userId)) {
      _typing.remove(m.sender.userId)?.cancel();
    }
    _lastSeq = max(_lastSeq, m.seq);
    if (newer || stored) _afterMessageState(m, stored: stored);
  }

  bool _forceInsert = false;

  bool _mayInsert(ChatMessage m, int? itemRev) {
    if (_forceInsert) return true;
    if (itemRev != null && itemRev <= _syncedRev) return false;
    if (_msgs.isEmpty) return true;
    return m.seq > _msgs.first.seq;
  }

  void _afterMessageState(ChatMessage m, {required bool stored}) {
    if (stored) _batch.putMessages.add(m);
    if (m.isTombstone) {
      if (_tombstones.add(m.id)) evictor.messageRemoved(m.id);
      _batch.addTombstoneIds.add(m.id);
    }
    final preview = ReplyPreview.of(m);
    for (var i = 0; i < _msgs.length; i++) {
      if (_msgs[i].replyTo?.messageId == m.id) {
        _msgs[i] = _msgs[i].copyWith(replyTo: preview);
        _byId[_msgs[i].id] = _msgs[i];
      }
    }
    _batch.replyPreviewUpdates[m.id] = preview;
    final pin = _pin;
    if (pin != null && pin.message.id == m.id) {
      if (m.isTombstone) {
        _pin = null;
      } else if (m.rev > pin.message.rev) {
        _pin = pin.withMessage(m);
      }
    }
  }

  void _reconcile(ChatMessage m) {
    if (!_isMine(m)) return;
    final i = _outbox.indexWhere((e) => e.clientMsgId == m.clientMsgId);
    if (i < 0) return;
    _outbox.removeAt(i);
    _batch.removeOutbox.add(m.clientMsgId);
  }

  void _applyHidden(String id) {
    _hidden.add(id);
    _batch.addHiddenIds.add(id);
    _batch.removeMessageIds.add(id);
    _removeFromCache(id);
    evictor.messageRemoved(id);
    for (var i = 0; i < _msgs.length; i++) {
      final r = _msgs[i].replyTo;
      if (r != null && r.messageId == id) {
        _msgs[i] = _msgs[i].copyWith(replyTo: r.asHidden());
        _byId[_msgs[i].id] = _msgs[i];
      }
    }
    if (_pin?.message.id == id) _pin = null;
  }

  void _applyItem(ChatChange c) {
    switch (c) {
      case MessageChange():
        _applyMessage(c.message, insert: true, itemRev: c.rev);
      case HiddenChange():
        _applyHidden(c.messageId);
      case PinChange():
        if (c.rev <= _pinRev) return;
        _pinRev = c.rev;
        final p = c.pin;
        if (p == null ||
            _tombstones.contains(p.message.id) ||
            _hidden.contains(p.message.id) ||
            p.message.isTombstone) {
          _pin = null;
        } else {
          _pin = p.withMessage(_sanitize(p.message));
        }
        if (p != null) {
          _applyMessage(p.message, insert: false, itemRev: c.rev);
        }
      case SenderDeletedChange():
        _applyDeletedAccount(c.userId, c.name);
      case UnknownChange():
        break;
    }
  }

  void _applyDeletedAccount(String userId, String? name) {
    _batch.deletedAccounts.add(DeletedAccountRewrite(userId, name));
    for (var i = 0; i < _msgs.length; i++) {
      _msgs[i] = _msgs[i].rewriteDeletedAccount(userId, name);
      _byId[_msgs[i].id] = _msgs[i];
    }
    final p = _pin;
    if (p != null) {
      var np = p.withMessage(p.message.rewriteDeletedAccount(userId, name));
      if (p.pinnedByUserId == userId) np = np.withoutPinner();
      _pin = np;
    }
    _members = [
      for (final m in _members)
        if (m.userId != userId) m
    ];
    _typing.remove(userId)?.cancel();
  }

  // ---- catch-up (rules 3 and 6, chat-ws section 8) ----
  Future<void> _catchUp() {
    if (_catching != null) {
      _catchAgain = true;
      return _catching!;
    }
    final f = _runCatchUp().whenComplete(() => _catching = null);
    _catching = f;
    return f;
  }

  Future<void> _runCatchUp() async {
    do {
      _catchAgain = false;
      await _catchOnce();
    } while (_catchAgain && !_disposed);
  }

  Future<void> _catchOnce() async {
    if (_phase == ChatPhase.lostAccess || _phase == ChatPhase.ended) return;
    try {
      while (true) {
        final after = _syncedRev;
        final r = await transport.changes(ref, after: after, limit: 200);
        if (r.rev < after) {
          // The server was restored from a backup: reload, outbox kept.
          await reload();
          return;
        }
        for (final c in r.changes) {
          _applyItem(c);
        }
        _myRead = max(_myRead, r.myReadSeq);
        _othersRead = max(_othersRead, r.othersReadSeq);
        _syncedRev = max(_syncedRev, r.nextRev);
        _knownHead = max(_knownHead, r.rev);
        _offline = false;
        _dropBufferUpToSynced();
        _commit();
        if (!r.hasMore) break;
      }
      _drainBuffer();
    } on ChatFailure catch (f) {
      if (f.isNotFound) {
        await _lost();
      } else {
        _offline = f.offline || _offline;
        _notify();
      }
    }
  }

  void _dropBufferUpToSynced() =>
      _buffer.removeWhere((rev, _) => rev <= _syncedRev);

  void _drainBuffer() {
    var applied = false;
    while (_buffer.containsKey(_syncedRev + 1)) {
      final c = _buffer.remove(_syncedRev + 1);
      if (c != null) _applyItem(c);
      _syncedRev++;
      applied = true;
    }
    if (applied) _commit();
  }

  /// Rule 3: a response older than `synced_rev` is brought up to date with
  /// the changes after its own rev before it is stored or shown. Messages
  /// that were hidden meanwhile are dropped.
  Future<List<ChatMessage>> _freshen(
      List<ChatMessage> msgs, int responseRev) async {
    if (responseRev >= _syncedRev || msgs.isEmpty) return msgs;
    final byId = {for (final m in msgs) m.id: m};
    final order = [for (final m in msgs) m.id];
    var after = responseRev;
    while (true) {
      final r = await transport.changes(ref, after: after, limit: 200);
      if (r.rev < after) break; // Restore; the next catch-up reloads.
      for (final c in r.changes) {
        switch (c) {
          case MessageChange():
            final cur = byId[c.message.id];
            if (cur != null && c.message.rev > cur.rev) {
              byId[c.message.id] = c.message;
            }
          case HiddenChange():
            byId.remove(c.messageId);
          case SenderDeletedChange():
            for (final e in byId.entries.toList()) {
              byId[e.key] = e.value.rewriteDeletedAccount(c.userId, c.name);
            }
          default:
            break;
        }
      }
      after = r.nextRev;
      if (!r.hasMore) break;
    }
    return [for (final id in order) if (byId[id] != null) byId[id]!];
  }

  /// A message state from a write response.
  Future<void> _applyHttpMessage(ChatMessage m) async {
    final fresh = await _freshen([m], m.rev);
    if (fresh.isEmpty) {
      _applyHidden(m.id);
    } else {
      _applyMessage(fresh.first, insert: true, itemRev: null);
    }
    _commit();
  }

  // ---- frames (socket) ----
  @override
  void onChangeFrame(int rev, ChatChange? change) {
    if (!_loaded) {
      _early.add((rev, change));
      return;
    }
    _handleFrame(rev, change);
  }

  void _handleFrame(int rev, ChatChange? change) {
    if (_phase == ChatPhase.lostAccess || _phase == ChatPhase.ended) return;
    _knownHead = max(_knownHead, rev);
    if (rev <= _syncedRev) {
      // Newer wins; an uncached message is not inserted (rule 4).
      if (change != null) {
        _applyItem(change);
        _commit();
      }
      return;
    }
    if (rev == _syncedRev + 1) {
      if (change != null) _applyItem(change);
      _syncedRev = rev;
      _drainBuffer();
      _commit();
      return;
    }
    _buffer[rev] = change;
    _armGapTimer();
  }

  void _armGapTimer() {
    if (_gapTimer?.isActive ?? false) return;
    _gapTimer = clock.timer(gapWait, () {
      _gapTimer = null;
      if (_syncedRev < _knownHead) unawaited(_catchUp());
    });
  }

  @override
  void onHead(ConversationHead h) {
    _canPost = h.canPost;
    _canModerate = h.canModerate;
    _readOnlyReason = h.readOnlyReason;
    _myRead = max(_myRead, h.myReadSeq);
    _othersRead = max(_othersRead, h.othersReadSeq);
    if (!_loaded) {
      _knownHead = max(_knownHead, h.rev);
      return;
    }
    if (h.rev < _syncedRev) {
      // Normal when frames arrive before the ack: catch up, never reload
      // unless the answer's head is below `after` (rule 6).
      unawaited(_catchUp());
    } else if (h.rev > _syncedRev) {
      _knownHead = max(_knownHead, h.rev);
      _armGapTimer();
    }
    _commit();
  }

  @override
  void onReadFrame(int myReadSeq, int othersReadSeq) {
    _myRead = max(_myRead, myReadSeq);
    _othersRead = max(_othersRead, othersReadSeq);
    _commit();
  }

  @override
  void onTypingFrame(String userId, int ttlSeconds) {
    if (userId == auth.userId) return;
    _typing.remove(userId)?.cancel();
    _typing[userId] = clock.timer(Duration(seconds: ttlSeconds), () {
      _typing.remove(userId);
      _notify();
    });
    _notify();
  }

  @override
  void onSubscribeError(ChatErrorCode code) {
    if (code == ChatErrorCode.notFound) {
      unawaited(_lost());
    }
    // limit_reached and the rest: polling covers this conversation.
    _updatePolling();
  }

  @override
  void onConnected() {
    _offline = false;
    _updatePolling();
    if (_loaded) unawaited(_catchUp());
  }

  void _onConnectionChanged() {
    _updatePolling();
    _notify();
  }

  void _updatePolling() {
    final shouldPoll = _visible &&
        _loaded &&
        _phase == ChatPhase.ready &&
        connection != ChatConnectionState.connected;
    if (shouldPoll && _pollTimer == null) {
      _pollTimer = clock.timer(pollInterval, _poll);
    } else if (!shouldPoll) {
      _pollTimer?.cancel();
      _pollTimer = null;
    }
  }

  void _poll() {
    _pollTimer = null;
    if (_disposed) return;
    unawaited(_catchUp().whenComplete(_updatePolling));
  }

  // ---- history ----
  Future<void> loadOlder() async {
    if (_loadingOlder || !_hasMoreHistory || _phase != ChatPhase.ready) return;
    _loadingOlder = true;
    _notify();
    try {
      final oldest = _msgs.isEmpty ? null : _msgs.first.seq;
      var older = await store.messages(ref, beforeSeq: oldest, limit: pageSize);
      var hasMore = _hasMoreHistory;
      if (older.isEmpty) {
        final page =
            await transport.messages(ref, beforeSeq: oldest, limit: pageSize);
        // Rule 3: a page older than synced_rev is caught up first. Older pages
        // never change synced_rev.
        older = await _freshen(page.messages, page.rev);
        hasMore = page.hasMore;
      } else {
        hasMore = true;
      }
      for (final m in older) {
        if (_hidden.contains(m.id)) continue;
        final s = _sanitize(m);
        if (_byId.containsKey(s.id)) continue;
        _put(s);
        _batch.putMessages.add(s);
      }
      _hasMoreHistory = hasMore;
      _offline = false;
      _commit();
    } on ChatFailure catch (f) {
      if (f.isNotFound) {
        await _lost();
      } else {
        _offline = f.offline;
      }
    } finally {
      _loadingOlder = false;
      _notify();
    }
  }

  // ---- outbox ----
  List<MentionInput> _toInputs(String body, List<MentionDraft> drafts) {
    final sorted = [...drafts]..sort((a, b) => a.start.compareTo(b.start));
    final out = <MentionInput>[];
    var lastEnd = -1;
    for (final d in sorted) {
      if (d.start < 0 || d.end > body.length || d.end - d.start < 2) continue;
      if (body[d.start] != '@' || d.start < lastEnd) continue;
      final off = TextOffsets.toCodePoints(body, d.start);
      final len = TextOffsets.toCodePoints(body, d.end) - off;
      if (len < 2 || len > 65 || out.length >= 20) continue;
      out.add(MentionInput(userId: d.userId, offset: off, length: len));
      lastEnd = d.end;
    }
    return out;
  }

  static bool _blank(String s) => s.trim().isEmpty;

  /// Queues a message: it is stored with its `client_msg_id` before the first
  /// attempt. False if not allowed (read-only, empty, too long).
  Future<bool> send(String text,
      {List<MentionDraft> mentions = const [], String? replyToId}) async {
    if (!_canPost || _blank(text) || TextOffsets.length(text) > 4000) {
      return false;
    }
    final entry = OutboxEntry(
      clientMsgId: _newId(),
      body: text,
      replyToId: replyToId,
      mentions: _toInputs(text, mentions),
      createdAt: clock.now(),
    );
    _outbox.add(entry);
    _batch.putOutbox.add(entry);
    _commit();
    await _storeChain;
    unawaited(_pump());
    return true;
  }

  /// Retries a failed entry. A failed reply whose target is gone is sent
  /// again without the reply and with a new `client_msg_id`.
  Future<void> retryOutbox(String clientMsgId) async {
    final i = _outbox.indexWhere((e) => e.clientMsgId == clientMsgId);
    if (i < 0) return;
    final e = _outbox[i];
    final newIdNeeded = e.failureCode == ChatErrorCode.clientMsgIdConflict ||
        (e.replyToId != null &&
            const {
              ChatErrorCode.messageDeleted,
              ChatErrorCode.senderDeleted,
              ChatErrorCode.notFound,
            }.contains(e.failureCode));
    if (newIdNeeded) {
      final fresh = OutboxEntry(
        clientMsgId: _newId(),
        body: e.body,
        replyToId: null,
        mentions: e.mentions,
        createdAt: e.createdAt,
      );
      _outbox[i] = fresh;
      _batch.removeOutbox.add(e.clientMsgId);
      _batch.putOutbox.add(fresh);
    } else {
      final r = e.copyWith(
          status: OutboxStatus.pending, attempts: 0, clearFailure: true);
      _outbox[i] = r;
      _batch.putOutbox.add(r);
    }
    _commit();
    unawaited(_pump());
  }

  Future<void> discardOutbox(String clientMsgId) async {
    _outbox.removeWhere((e) => e.clientMsgId == clientMsgId);
    _batch.removeOutbox.add(clientMsgId);
    _commit();
  }

  Duration _retryDelay(int attempts) {
    final base = retryDelaysSeconds[min(attempts, retryDelaysSeconds.length - 1)];
    return Duration(
        milliseconds: (base * 1000 * (0.5 + _random.nextDouble() * 0.5)).round());
  }

  /// One send in flight per conversation, in order.
  Future<void> _pump() async {
    if (_pumping || _disposed || !_loaded) return;
    if (_phase != ChatPhase.ready) return;
    _pumping = true;
    try {
      while (!_disposed && _phase == ChatPhase.ready) {
        final i = _outbox.indexWhere((e) => e.status == OutboxStatus.pending);
        if (i < 0) break;
        final e = _outbox[i];
        try {
          final m = await transport.send(ref, e.toOutgoing());
          _offline = false;
          final fresh = await _freshen([m], m.rev);
          if (fresh.isNotEmpty) {
            _applyMessage(fresh.first, insert: true, itemRev: null);
          } else {
            _applyHidden(m.id);
          }
          // Reconcile by client_msg_id even if the copy was not stored.
          if (_outbox.any((x) => x.clientMsgId == e.clientMsgId)) {
            _outbox.removeWhere((x) => x.clientMsgId == e.clientMsgId);
            _batch.removeOutbox.add(e.clientMsgId);
          }
          _commit();
        } on ChatFailure catch (f) {
          if (f.isRetryable) {
            _offline = f.offline;
            final attempts = e.attempts + 1;
            final upd = e.copyWith(attempts: attempts);
            final idx = _outbox.indexWhere((x) => x.clientMsgId == e.clientMsgId);
            if (idx >= 0) {
              _outbox[idx] = upd;
              _batch.putOutbox.add(upd);
            }
            _commit();
            final delay = f.status == 429
                ? (f.retryAfter ?? const Duration(seconds: 1))
                : _retryDelay(e.attempts);
            _retryTimer?.cancel();
            _retryTimer = clock.timer(delay, () => unawaited(_pump()));
            break;
          }
          if (f.isNotFound) {
            // The reply target may be hidden on another device: a state read
            // decides whether the conversation is really lost.
            try {
              await transport.state(ref);
            } on ChatFailure catch (g) {
              if (g.isNotFound) {
                await _lost();
                break;
              }
            }
          }
          final idx = _outbox.indexWhere((x) => x.clientMsgId == e.clientMsgId);
          if (idx >= 0) {
            final upd = e.copyWith(
                status: OutboxStatus.failed,
                failureCode: f.code == ChatErrorCode.unknown && f.isNotFound
                    ? ChatErrorCode.notFound
                    : f.code);
            _outbox[idx] = upd;
            _batch.putOutbox.add(upd);
          }
          _commit();
        }
      }
    } finally {
      _pumping = false;
    }
  }

  // ---- actions ----
  Future<ChatFailure?> _act(Future<void> Function() body) async {
    try {
      await body();
      _offline = false;
      return null;
    } on ChatFailure catch (f) {
      if (f.isNotFound) {
        // After a 404 on a write, a state read decides (a hidden message
        // answers the same 404).
        try {
          await transport.state(ref);
        } on ChatFailure catch (g) {
          if (g.isNotFound) await _lost();
        }
      }
      if (!_failures.isClosed) _failures.add(f);
      return f;
    }
  }

  Future<ChatFailure?> editMessage(String id, String text,
      {List<MentionDraft> mentions = const []}) {
    return _act(() async {
      if (_blank(text) || TextOffsets.length(text) > 4000) {
        throw const ChatFailure(
            status: 400, code: ChatErrorCode.invalidMessage);
      }
      final m = await transport.edit(ref, id, text, _toInputs(text, mentions));
      await _applyHttpMessage(m);
    });
  }

  Future<ChatFailure?> deleteForEveryone(String id) => _act(() async {
        final m = await transport.deleteForEveryone(ref, id);
        await _applyHttpMessage(m);
      });

  Future<ChatFailure?> deleteForMe(String id) => _act(() async {
        await transport.deleteForMe(ref, id);
        _applyHidden(id);
        _commit();
      });

  Future<ChatFailure?> react(String id, String key, {required bool on}) {
    return _act(() async {
      if (!isKnownReaction(key)) {
        throw const ChatFailure(
            status: 400, code: ChatErrorCode.invalidReaction);
      }
      final cur = _byId[id];
      if (on && cur != null) {
        final mine = [
          for (final r in cur.reactions)
            if (r.userIds.contains(auth.userId)) r.reaction
        ];
        if (!mine.contains(key) && mine.length >= chatMaxReactionsPerUser) {
          throw const ChatFailure(
              status: 409, code: ChatErrorCode.limitReached);
        }
      }
      final m = await transport.setReaction(ref, id, key, on);
      await _applyHttpMessage(m);
    });
  }

  /// [messageId] null unpins. `already_pinned` counts as success.
  Future<ChatFailure?> setPin(String? messageId) async {
    try {
      final st = await transport.setPin(ref, messageId);
      _applyState(st);
      _commit();
      return null;
    } on ChatFailure catch (f) {
      if (f.code == ChatErrorCode.alreadyPinned) return null;
      if (f.isNotFound) {
        try {
          await transport.state(ref);
        } on ChatFailure catch (g) {
          if (g.isNotFound) await _lost();
        }
      }
      if (!_failures.isClosed) _failures.add(f);
      return f;
    }
  }

  // ---- read state and typing ----
  /// The view reports the highest `seq` the user has seen; the position is
  /// sent debounced and only grows.
  void reportViewed(int seq) {
    if (seq <= _myRead || seq <= _wantRead) return;
    _wantRead = seq;
    _readTimer?.cancel();
    _readTimer = clock.timer(readDebounce, () => unawaited(_flushRead()));
  }

  /// Sends a read position that still waits for its delay. Call it right
  /// before [dispose]: otherwise what was just read stays unread on the server.
  Future<void> flushRead() {
    _readTimer?.cancel();
    return _flushRead();
  }

  Future<void> _flushRead() async {
    if (_wantRead <= _myRead || _disposed) return;
    if (_phase == ChatPhase.lostAccess || _phase == ChatPhase.ended) return;
    final target = _wantRead;
    try {
      final r = await transport.markRead(ref, target);
      if (_disposed) return;
      _myRead = max(_myRead, r.myReadSeq);
      _othersRead = max(_othersRead, r.othersReadSeq);
      _serverUnread = r.unread;
      _commit();
    } on ChatFailure catch (f) {
      if (f.isNotFound && !_disposed) await _lost();
    }
  }

  /// Call on every keystroke; sends at most one `typing` frame per
  /// [typingThrottle], only when posting is allowed.
  void userTyping() {
    if (!_canPost) return;
    final now = clock.now();
    final last = _lastTypingSent;
    if (last != null && now.difference(last) < typingThrottle) return;
    if (sockets?.sendTyping(ref) ?? false) _lastTypingSent = now;
  }
}

String _uuidV4() {
  final r = Random.secure();
  final b = List<int>.generate(16, (_) => r.nextInt(256));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  String h(int i) => b[i].toRadixString(16).padLeft(2, '0');
  return '${h(0)}${h(1)}${h(2)}${h(3)}-${h(4)}${h(5)}-${h(6)}${h(7)}-'
      '${h(8)}${h(9)}-${h(10)}${h(11)}${h(12)}${h(13)}${h(14)}${h(15)}';
}
