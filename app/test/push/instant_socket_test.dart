// No widget binding here: it would replace the HttpClient.
import 'dart:io';

import 'package:dongino/push/instant_listener.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  late HttpServer server;
  late List<String> paths;

  setUp(() async {
    paths = [];
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((request) async {
      paths.add(request.uri.path);
      final status = int.tryParse(request.uri.pathSegments.first);
      if (status != null) {
        // A redirect to an address that would accept the connection.
        request.response
          ..statusCode = status
          ..headers.set(HttpHeaders.locationHeader, '/ok');
        await request.response.close();
        return;
      }
      final socket = await WebSocketTransformer.upgrade(request);
      socket.add('hello');
    });
  });
  tearDown(() => server.close(force: true));

  Future<InstantSocket> connect(String path) =>
      connectInstantSocket(Uri.parse('ws://127.0.0.1:${server.port}$path'));

  test('connects where there is a WebSocket', () async {
    final socket = await connect('/ok');
    expect(await socket.frames.first, 'hello');
    expect(paths, ['/ok']);
  });

  for (final status in [301, 302, 303, 307, 308]) {
    test('follows no $status redirect', () async {
      await expectLater(connect('/$status'), throwsA(isA<WebSocketException>()));
      expect(paths, ['/$status']);
    });
  }
}
