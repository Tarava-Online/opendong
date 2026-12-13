import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';

import 'api_error.dart';
import 'file_models.dart';

/// Typed client for the `files` tag of the contract. Every failure is thrown
/// as an [ApiException]. The [Dio] must carry the auth interceptor.
class FilesApi {
  FilesApi(this._dio);

  final Dio _dio;

  /// One page, newest first.
  Future<EventFilePage> list(
    String groupId,
    String eventId, {
    int limit = 50,
    String? cursor,
  }) => _guard(() async {
    final response = await _dio.request<Object?>(
      _files(groupId, eventId),
      queryParameters: {'limit': limit, 'cursor': ?cursor},
      options: Options(method: 'GET'),
    );
    return EventFilePage.fromJson(
      _map(response.data),
      nextCursor: response.headers.value('next-cursor'),
    );
  });

  /// One file per request. The same [uploadId] with the same bytes is stored
  /// once, so a retry is safe.
  Future<EventFile> upload(
    String groupId,
    String eventId, {
    required String uploadId,
    required String name,
    required Uint8List bytes,
    void Function(int sent, int total)? onProgress,
    CancelToken? cancel,
  }) => _guard(() async {
    final response = await _dio.request<Object?>(
      _files(groupId, eventId),
      queryParameters: {'upload_id': uploadId},
      data: FormData.fromMap({
        'file': MultipartFile.fromBytes(bytes, filename: name),
      }),
      options: Options(
        method: 'POST',
        // The server gives one body ten minutes.
        sendTimeout: const Duration(minutes: 10),
        receiveTimeout: const Duration(minutes: 2),
      ),
      onSendProgress: onProgress,
      cancelToken: cancel,
    );
    return EventFile.fromJson(_map(response.data));
  });

  Future<void> delete(String groupId, String eventId, String fileId) =>
      _guard(() async {
        await _dio.request<Object?>(
          _file(groupId, eventId, fileId),
          options: Options(method: 'DELETE'),
        );
      });

  Future<EventFileDownload> download(
    String groupId,
    String eventId,
    String fileId, {
    CancelToken? cancel,
  }) => _guard(() async {
    final response = await _dio.request<Object?>(
      '${_file(groupId, eventId, fileId)}/download',
      options: Options(method: 'GET'),
      cancelToken: cancel,
    );
    return EventFileDownload.fromJson(_map(response.data));
  });

  static String _files(String groupId, String eventId) =>
      '/v1/groups/${Uri.encodeComponent(groupId)}'
      '/events/${Uri.encodeComponent(eventId)}/files';

  static String _file(String groupId, String eventId, String fileId) =>
      '${_files(groupId, eventId)}/${Uri.encodeComponent(fileId)}';

  static Map<String, Object?> _map(Object? body) => Map<String, Object?>.from(
    (body is String ? jsonDecode(body) : body)! as Map,
  );

  Future<T> _guard<T>(Future<T> Function() operation) async {
    try {
      return await operation();
    } on DioException catch (e) {
      throw ApiException.fromDio(e);
    } on FormatException {
      throw const ApiException(ApiErrorCode.unknown);
    } on TypeError {
      throw const ApiException(ApiErrorCode.unknown);
    }
  }
}
