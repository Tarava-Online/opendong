import 'package:chat_kit/chat_kit.dart';

/// The chat socket address for the API at [baseUrl]: `wss://<host>/v1/chat/ws`
/// (`ws://` only for the loopback address that debug builds may use). It has no
/// user info, no query and no fragment: the one-time ticket goes in the first
/// frame, requested over HTTPS. Null when there is no usable server.
Uri? chatSocketUri(String baseUrl) {
  final base = Uri.tryParse(baseUrl);
  if (base == null || base.host.isEmpty) return null;
  final scheme = switch (base.scheme) {
    'https' => 'wss',
    'http' => 'ws',
    _ => null,
  };
  if (scheme == null) return null;
  final prefix = base.path.endsWith('/')
      ? base.path.substring(0, base.path.length - 1)
      : base.path;
  return Uri(
    scheme: scheme,
    host: base.host,
    port: base.hasPort ? base.port : null,
    path: '$prefix/v1/chat/ws',
  );
}

/// The kit's [WebSocketChannelFactory] on the app's base URL.
ChatSocketFactory chatSocketFactoryFor(String baseUrl) {
  final uri = chatSocketUri(baseUrl);
  if (uri == null) return const _NoServerSocketFactory();
  return WebSocketChannelFactory(uri);
}

/// No server is configured: opening fails, the manager keeps backing off.
class _NoServerSocketFactory implements ChatSocketFactory {
  const _NoServerSocketFactory();

  @override
  Future<ChatSocket> open() =>
      Future<ChatSocket>.error(StateError('no server configured'));
}
