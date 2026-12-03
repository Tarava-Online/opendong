// Spike for DONG-84 (T0): decrypt the example of RFC 8291, appendix A.
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:webpush_encryption/webpush_encryption.dart';

Uint8List _b64(String s) => base64Url.decode(base64Url.normalize(s));

void main() {
  test('decrypts the RFC 8291 example message', () async {
    final private = _b64('q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94');
    final public = _b64(
      'BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcx'
      'aOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4',
    );
    // The RFC gives the raw scalar; the package wants PKCS#8.
    final pkcs8 = <int>[
      0x30, 0x81, 0x87, 0x02, 0x01, 0x00, 0x30, 0x13, 0x06, 0x07, 0x2a, 0x86,
      0x48, 0xce, 0x3d, 0x02, 0x01, 0x06, 0x08, 0x2a, 0x86, 0x48, 0xce, 0x3d,
      0x03, 0x01, 0x07, 0x04, 0x6d, 0x30, 0x6b, 0x02, 0x01, 0x01, 0x04, 0x20,
      ...private,
      0xa1, 0x44, 0x03, 0x42, 0x00,
      ...public,
    ];
    final keys = await WebPushKeySet.fromMap({
      'priv': pkcs8,
      'p256dh': public,
      'auth': _b64('BTBZMqHH6r4Tts7J_aSIgg'),
    });
    final message = _b64(
      'DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27ml'
      'mlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT'
      'pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN',
    );

    final plain = await WebPush().decrypt(keys, message);

    expect(utf8.decode(plain), 'When I grow up, I want to be a watermelon');
  });
}
