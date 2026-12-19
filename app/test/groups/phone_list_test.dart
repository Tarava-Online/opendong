import 'package:dongino/core/phone_list.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('lines, commas, Persian commas and spaces separate numbers', () {
    final list = parsePhoneList('09121111111\n09122222222, 09123333333،09124444444');
    expect(list.valid, [
      '09121111111',
      '09122222222',
      '09123333333',
      '09124444444',
    ]);
    expect(list.invalid, 0);
  });

  test('Persian digits become ASCII, dashes and marks are dropped', () {
    final list = parsePhoneList('۰۹۱۲-۱۱۱-۱۱۱۱ +989121111112');
    expect(list.valid, ['09121111111', '+989121111112']);
  });

  test('bad entries are counted and duplicates count once', () {
    final list = parsePhoneList('abc 123 09121111111 09121111111 0912x');
    expect(list.valid, ['09121111111']);
    expect(list.invalid, 3);
  });

  test('empty input has nothing in it', () {
    final list = parsePhoneList(' ,\n ');
    expect(list.valid, isEmpty);
    expect(list.invalid, 0);
  });
}
