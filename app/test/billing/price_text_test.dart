import 'package:dongino/billing/price_text.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('reads Persian, Arabic and Latin digits with group separators', () {
    expect(priceAmount('۱۰۵٬۰۰۰ تومان'), 105000);
    expect(priceAmount('١٠٥،٠٠٠ تومان'), 105000);
    expect(priceAmount('105,000 Toman'), 105000);
    expect(priceAmount('919000'), 919000);
  });

  test('refuses text that is not a plain whole amount', () {
    expect(priceAmount('رایگان'), isNull);
    expect(priceAmount('10.5 USD'), isNull);
    expect(priceAmount(''), isNull);
  });

  test('per 30 days keeps the store text around the number and its script', () {
    // 239,000 for 90 days = 79,667 per 30 days.
    expect(pricePer30Days('۲۳۹٬۰۰۰ تومان', 90), '۷۹٬۶۶۷ تومان');
    expect(pricePer30Days('919,000 T', 365), '75,534 T');
    expect(pricePer30Days('x', 90), isNull);
  });

  test('saving against the 30 day plan is rounded and never negative', () {
    // 105,000 x 3 = 315,000 against 239,000: 24 percent.
    expect(savingPercent('۱۰۵٬۰۰۰ تومان', '۲۳۹٬۰۰۰ تومان', 90), 24);
    expect(savingPercent('105,000', '919,000', 365), 28);
    // Dearer than the base plan: no saving to show.
    expect(savingPercent('100', '400', 90), isNull);
    expect(savingPercent('100', 'free', 90), isNull);
  });
}
