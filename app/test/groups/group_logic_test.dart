import 'package:dongino/api/group_models.dart';
import 'package:dongino/config/app_config.dart';
import 'package:dongino/core/invite_code.dart';
import 'package:dongino/core/weight.dart';
import 'package:dongino/features/groups/households.dart';
import 'package:dongino/features/groups/permissions.dart';
import 'package:flutter_test/flutter_test.dart';

import '../helpers/groups.dart';

Person _person(Map<String, Object?> json) => Person.fromJson(json);

/// Ali (admin, me) pays for Sara and a child; Reza pays for himself.
List<Person> _people() => twoHouseholds().map(_person).toList();

void main() {
  group('invite code', () {
    test('lower case, spaces, dashes and pasted marks are accepted', () {
      for (final input in [
        'ABCDE-FGHJK',
        'abcde fghjk',
        '  abc-de fgh-jk ',
        // Wrapped in direction marks, as the share text carries it.
        '${String.fromCharCode(0x2066)}ABCDE-FGHJK${String.fromCharCode(0x2069)}',
        'abcdefghjk${String.fromCharCode(0x200F)}',
      ]) {
        expect(normalizeInviteCode(input), 'ABCDEFGHJK', reason: input);
      }
    });

    test('I and L read as 1, O as 0, Persian digits as ASCII', () {
      expect(normalizeInviteCode('iIlLoO۱۲٣4'), '1111001234');
    });

    test('anything else is refused', () {
      for (final input in [
        '',
        'ABCDE-FGHJ',
        'ABCDE-FGHJKM',
        'ABCDE-FGHJU', // U is not in the alphabet
        'ابجدهوزحطی',
        'ABCDE_FGHJK',
      ]) {
        expect(normalizeInviteCode(input), isNull, reason: input);
      }
    });

    test('is shown in two halves', () {
      expect(formatInviteCode('abcdefghjk'), 'ABCDE-FGHJK');
      expect(formatInviteCode('nope'), 'nope');
    });
  });

  group('weight', () {
    test('formats as a Persian fraction', () {
      expect(formatWeight(1000), '۱');
      expect(formatWeight(750), '۰٫۷۵');
      expect(formatWeight(500), '۰٫۵');
      expect(formatWeight(250), '۰٫۲۵');
      expect(formatWeight(333), '۰٫۳۳۳');
      expect(formatWeight(50), '۰٫۰۵');
      expect(formatWeight(1), '۰٫۰۰۱');
      expect(formatWeight(500, persian: false), '0.5');
    });

    test('custom input is 1..1000, Persian digits accepted', () {
      expect(parseWeight('1'), 1);
      expect(parseWeight(' ۴۰۰ '), 400);
      expect(parseWeight('1000'), 1000);
      for (final bad in ['', '0', '1001', '-5', '0.5', '۰٫۵', 'x']) {
        expect(parseWeight(bad), isNull, reason: bad);
      }
    });
  });

  group('households', () {
    test('each bearer heads the people who point at them', () {
      final households = groupHouseholds(_people());
      expect(
        [
          for (final h in households) [for (final p in h.everyone) p.id],
        ],
        [
          ['p1', 'p3', 'p4'],
          ['p2'],
        ],
      );
    });

    test('the bearer comes first even when listed after the others', () {
      final households = groupHouseholds(_people().reversed.toList());
      expect(households.last.bearer.id, 'p1');
      expect(households.last.others.map((p) => p.id), ['p4', 'p3']);
    });

    test('nobody is lost when a bearer is missing or itself borne', () {
      final people = [
        _person(personJson('a', bearer: 'gone')),
        _person(personJson('b')),
        _person(personJson('c', bearer: 'a')),
      ];
      final shown = [
        for (final h in groupHouseholds(people)) ...h.everyone.map((p) => p.id),
      ];
      expect(shown, unorderedEquals(['a', 'b', 'c']));
    });
  });

  group('permissions', () {
    final people = _people();
    Person byId(String id) => people.firstWhere((p) => p.id == id);

    List<bool> flags(PersonPermissions p) => [
      p.name,
      p.weight,
      p.bearer,
      p.role,
      p.guardian,
      p.remove,
    ];

    // name, weight, bearer, role, guardian, remove
    test('an admin on another member', () {
      expect(
        flags(permissionsFor(byId('p2'), myPersonId: 'p1', isAdmin: true)),
        [false, true, true, true, false, true],
      );
    });

    test('an admin on themself leaves instead of removing', () {
      expect(
        flags(permissionsFor(byId('p1'), myPersonId: 'p1', isAdmin: true)),
        [false, true, true, true, false, false],
      );
    });

    test('an admin on a dependent', () {
      expect(
        flags(permissionsFor(byId('p4'), myPersonId: 'p2', isAdmin: true)),
        [true, true, true, false, true, true],
      );
    });

    test('a guardian on their dependent', () {
      expect(
        flags(permissionsFor(byId('p4'), myPersonId: 'p1', isAdmin: false)),
        [true, true, true, false, false, true],
      );
    });

    test('a member on others and on themself changes nothing', () {
      for (final id in ['p1', 'p2', 'p4']) {
        final p = permissionsFor(byId(id), myPersonId: 'p2', isAdmin: false);
        expect(p.canEdit, isFalse, reason: id);
        expect(p.remove, isFalse, reason: id);
      }
    });

    test('bearers: active members who bear their own share', () {
      List<String> ids(String target, List<Person> from) => [
        for (final p in eligibleBearers(
          from.firstWhere((p) => p.id == target),
          from,
        ))
          p.id,
      ];
      // A dependent: no dependents, nobody borne by someone else.
      expect(ids('p4', people), ['p1', 'p2']);
      // A borne member may go back to paying for themself.
      expect(ids('p3', people), ['p1', 'p2', 'p3']);
      // Someone who bears others cannot get another bearer.
      expect(ids('p1', people), ['p1']);
      // A deleted account is not offered.
      final withDeleted = [
        ...people,
        _person(personJson('p9', name: null)),
      ];
      expect(ids('p4', withDeleted), ['p1', 'p2']);
    });
  });

  group('server address', () {
    String usable(String url, {required bool debug}) =>
        AppConfig.usableBaseUrl(url, debug: debug);

    test('https always', () {
      for (final debug in [true, false]) {
        expect(
          usable('https://api.example.org', debug: debug),
          'https://api.example.org',
        );
      }
    });

    test('http only to this device and only in debug', () {
      for (final url in ['http://127.0.0.1:8000', 'http://localhost:8000']) {
        expect(usable(url, debug: true), url);
        expect(usable(url, debug: false), isEmpty);
      }
      for (final url in [
        'http://api.example.org',
        'http://10.0.2.2:8000',
        'http://127.0.0.1.example.org',
        'http://127.0.0.1@example.org',
        'ftp://localhost',
        'localhost:8000',
        '',
      ]) {
        expect(usable(url, debug: true), isEmpty, reason: url);
      }
    });
  });
}
