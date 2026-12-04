import 'dart:async';

import 'package:web_socket_channel/web_socket_channel.dart';

import 'interfaces.dart';

/// Default [ChatSocketFactory] on `web_socket_channel` (BSD-3-Clause).
/// [url] is `wss://<api host>/v1/chat/ws`; it carries no credentials.
class WebSocketChannelFactory implements ChatSocketFactory {
  const WebSocketChannelFactory(this.url,
      {this.connectTimeout = const Duration(seconds: 10)});

  final Uri url;
  final Duration connectTimeout;

  @override
  Future<ChatSocket> open() async {
    final channel = WebSocketChannel.connect(url);
    try {
      await channel.ready.timeout(connectTimeout);
    } catch (e) {
      unawaited(channel.sink.close());
      rethrow;
    }
    return _ChannelSocket(channel);
  }
}

class _ChannelSocket implements ChatSocket {
  _ChannelSocket(this._channel) {
    _channel.stream.listen(
      (data) {
        // Text frames only; a binary frame is ignored.
        if (data is String) _frames.add(data);
      },
      onError: (Object _) {},
      onDone: () {
        if (!_frames.isClosed) unawaited(_frames.close());
        if (!_closed.isCompleted) {
          _closed.complete(
              ChatSocketClose(_channel.closeCode, _channel.closeReason));
        }
      },
      cancelOnError: false,
    );
  }

  final WebSocketChannel _channel;
  final StreamController<String> _frames = StreamController<String>();
  final Completer<ChatSocketClose> _closed = Completer<ChatSocketClose>();

  @override
  Stream<String> get frames => _frames.stream;

  @override
  void send(String frame) => _channel.sink.add(frame);

  @override
  Future<void> close([int? code, String? reason]) async {
    try {
      await _channel.sink.close(code, reason);
    } catch (_) {}
  }

  @override
  Future<ChatSocketClose> get closed => _closed.future;
}
