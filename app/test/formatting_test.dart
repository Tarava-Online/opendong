import 'package:dongino/core/formatting.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  group('toPersianDigits', () {
    test('converts ASCII digits', () {
      expect(toPersianDigits('0123456789'), '۰۱۲۳۴۵۶۷۸۹');
    });
    test('converts Arabic-Indic digits and keeps other characters', () {
      expect(toPersianDigits('٠١٢ a,b-۳'), '۰۱۲ a,b-۳');
    });
    test('empty string', () {
      expect(toPersianDigits(''), '');
    });
  });

  group('formatToman', () {
    test('zero', () => expect(formatToman(0), '۰ تومان'));
    test('one digit group', () {
      expect(formatToman(1), '۱ تومان');
      expect(formatToman(999), '۹۹۹ تومان');
    });
    test('thousand', () => expect(formatToman(1000), '۱,۰۰۰ تومان'));
    test('millions', () {
      expect(formatToman(1250000), '۱,۲۵۰,۰۰۰ تومان');
    });
    test('negative', () {
      expect(formatToman(-1), '−۱ تومان');
      expect(formatToman(-1250000), '−۱,۲۵۰,۰۰۰ تومان');
    });
  });
}
